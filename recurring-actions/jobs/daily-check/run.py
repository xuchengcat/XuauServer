#!/usr/bin/env python3
import argparse,concurrent.futures,fcntl,json,os,subprocess,sys,time
from datetime import datetime,timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from checks import github_check,storage_check,movie_check
from im_rewards import im_rewards_check
ROOT=Path(__file__).resolve().parents[2]

def atomic(path,data):
 path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix(path.suffix+'.tmp')
 with tmp.open('w') as f:json.dump(data,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
 tmp.chmod(0o600);tmp.replace(path)

def load(path,default):return json.loads(path.read_text()) if path.exists() else default

def report_text(now,results):
 headings=[('github','GitHub'),('storage','存储变化'),('moviepilot','MoviePilot 昨日下载'),('im_rewards','智己奖励话题')];text=[f'每日检查 · {now:%Y-%m-%d %H:%M}（北京时间）']
 if any(r.get('errors') or r.get('alerts') for r in results.values()):text.append('⚠ 有异常/增长提醒，详见下方。')
 else:text.append('检查完成。')
 for k,title in headings:
  r=results.get(k,{'lines':['本次未采集']});text+=['','【'+title+'】']+r.get('lines',[])
  for e in r.get('errors',[]):text.append('⚠ '+e)
 text+=['','存储阈值：Linux 根目录所在 SSD +5 GiB，HDD +50 GiB（对比上次成功检查）。','[daily-check:'+now.strftime('%Y-%m-%d')+']']
 raw='\n'.join(text)
 if len(raw)>10000:raw=raw[:9800]+'\n…内容较多，完整结果已保存在服务器。\n[daily-check:'+now.strftime('%Y-%m-%d')+']'
 return raw

def collect(config,baseline,now):
 result={};candidate=dict(baseline)
 def github():return github_check(config,baseline.get('github'))
 def storage():return storage_check(config,baseline.get('storage'))
 def movie():return movie_check(config,now)
 def im_rewards():return im_rewards_check(config,baseline.get('im_rewards'),now)
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
  futures={pool.submit(f):k for k,f in [('github',github),('storage',storage),('moviepilot',movie),('im_rewards',im_rewards)]}
  for future in concurrent.futures.as_completed(futures):
   k=futures[future]
   try:
    value=future.result()
    if k=='moviepilot':result[k]=value
    else:result[k],candidate[k]=value
   except Exception as e:result[k]={'lines':[],'errors':[str(e)[:180]]}
 candidate['captured_at']=now.isoformat();return result,candidate

def finish(run,path,baseline_path):
 atomic(baseline_path,run['candidate_baseline']);run['status']='sent';run['confirmed_at']=datetime.now(timezone.utc).isoformat();atomic(path,run)

def main():
 os.umask(0o077);parser=argparse.ArgumentParser();parser.add_argument('--check-only',action='store_true');args=parser.parse_args()
 config=load(ROOT/'config.json',{});now=datetime.now(ZoneInfo(config['timezone']));run_id=now.strftime('%Y-%m-%d');state=ROOT/'state';path=state/'runs'/f'{run_id}.json';baseline_path=state/'baseline.json'
 with (state/'daily-check.lock').open('a') as lock:
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:print('检查已在运行，跳过重叠触发');return 0
  if args.check_only:
   result,_=collect(config,load(baseline_path,{}),now);print(report_text(now,result));atomic(ROOT/'logs'/'preview.json',result);return 0
  run=load(path,{})
  if run.get('status')=='sent':print('本日已推送，跳过重复触发：'+run_id);return 0
  receipt=state/'runs'/f'{run_id}.receipt.json'
  if receipt.exists() and run:
   finish(run,path,baseline_path);print('已有发送回执，补写基线后跳过发送');return 0
  if not run:
   result,candidate=collect(config,load(baseline_path,{}),now)
   run={'run_id':run_id,'status':'prepared','created_at':now.isoformat(),'results':result,'candidate_baseline':candidate,'report':report_text(now,result)};atomic(path,run)
  # Stable UUID is deduplicated by Lark for one hour. Stop blind retries beyond that window.
  if run.get('first_attempt_at') and time.time()-run['first_attempt_at']>3000:
   print('上次推送结果尚未确认且已超出安全重试窗口，请人工核查；日报仍在state/runs中',file=sys.stderr);return 2
  run.setdefault('first_attempt_at',time.time());run['attempts']=run.get('attempts',0)+1;atomic(path,run)
  txt=ROOT/'logs'/f'{run_id}.txt';txt.write_text(run['report']);txt.chmod(0o600)
  cmd=['/mnt/SDD128G/lark-codex-bridge/node_modules/node/bin/node',str(Path(__file__).with_name('notify.mjs')),str(txt),str(receipt),config['chat_id'],'daily-check:'+run_id]
  try:
   done=subprocess.run(cmd,capture_output=True,text=True,timeout=90)
   if done.returncode or not receipt.exists():raise RuntimeError('飞书发送失败或结果未确认')
  except Exception as e:run['last_send_error']=str(e);atomic(path,run);print(str(e),file=sys.stderr);return 1
  finish(run,path,baseline_path);print('日报已发送：'+run_id);return 0
if __name__=='__main__':raise SystemExit(main())
