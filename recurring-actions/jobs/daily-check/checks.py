"""Read-only daily collectors. Standard library only; never restart/delete/download."""
import base64,copy,json,os,sqlite3,subprocess,time,urllib.request,urllib.error,urllib.parse
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from functools import lru_cache
GIB=1024**3

@lru_cache(maxsize=1)
def github_headers():
 headers={'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'XuauServer-daily-check'}
 # Reuse the server's existing GitHub credential helper in memory; never store/log tokens.
 try:
  p=subprocess.run(['git','-C','/mnt/SDD128G','credential','fill'],input='protocol=https\nhost=github.com\npath=xuchengcat/XuauServer.git\n\n',text=True,capture_output=True,timeout=15,env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GCM_INTERACTIVE':'never'})
  values=dict(line.split('=',1) for line in p.stdout.splitlines() if '=' in line)
  if p.returncode==0 and values.get('password'):headers['Authorization']='Bearer '+values['password']
 except (OSError,subprocess.TimeoutExpired):pass
 return headers

def github_get(path):
 req=urllib.request.Request('https://api.github.com'+path,headers=github_headers())
 for attempt in range(3):
  try:
   with urllib.request.urlopen(req,timeout=25) as response:return json.load(response)
  except urllib.error.HTTPError as e:
   if e.code in (403,429):raise RuntimeError('GitHub限流/拒绝访问，保留上次基线') from None
   if e.code<500 or attempt==2:raise RuntimeError('GitHub HTTP '+str(e.code)) from None
  except (OSError,TimeoutError):
   if attempt==2:raise RuntimeError('GitHub连接失败/超时') from None
  time.sleep(2**attempt)

def pages(path,fetch=github_get):
 result=[]
 for page in range(1,21):
  chunk=fetch(path+('&' if '?' in path else '?')+'per_page=100&page='+str(page))
  if not isinstance(chunk,list):raise RuntimeError('GitHub响应结构异常')
  result.extend(chunk)
  if len(chunk)<100:return result
 raise RuntimeError('GitHub分页超出上限，保留基线')

def issue_summary(rows):
 return {str(r['number']):{k:r.get(k) for k in ['number','title','state','updated_at','created_at','comments','html_url']}|{'kind':'PR' if 'pull_request' in r else 'Issue'} for r in rows}

def github_check(config,previous,fetch=github_get):
 repos=pages('/users/'+urllib.parse.quote(config['github_user'])+'/repos?type=owner',fetch)
 new=copy.deepcopy(previous or {});new.setdefault('repos',{});lines=[];errors=[];initial=not previous
 for repo in sorted(repos,key=lambda r:r['full_name'].lower()):
  name=repo['full_name'];old=(previous or {}).get('repos',{}).get(name)
  try:
   rows=pages('/repos/'+name+'/issues?state=all&sort=updated&direction=desc',fetch);issues=issue_summary(rows)
   counts={k:repo.get(k,0) for k in ['stargazers_count','forks_count','subscribers_count'] if k in repo}
   entry={'counts':counts,'issues':issues,'url':repo['html_url'],'updated_at':repo.get('updated_at')};new['repos'][name]=entry
   open_issues=[i for i in issues.values() if i['kind']=='Issue' and i['state']=='open'];open_prs=[i for i in issues.values() if i['kind']=='PR' and i['state']=='open']
   label=name.split('/')[-1];changes=[]
   for key,text in [('stargazers_count','Star'),('forks_count','Fork')]:
    cur=counts.get(key,0);prior=(old or {}).get('counts',{}).get(key)
    changes.append(f'{text} {cur}'+(f'（{cur-prior:+d}）' if prior is not None and cur!=prior else ''))
   lines.append(f'• {label}：'+ '，'.join(changes)+f'；未关闭 Issue {len(open_issues)} / PR {len(open_prs)}')
   if old:
    for n,i in issues.items():
     was=old.get('issues',{}).get(n)
     if was is None or any(was.get(k)!=i.get(k) for k in ['state','comments','updated_at','title']):
      kind='新增' if was is None else ('已关闭' if i['state']=='closed' and was['state']=='open' else '重新打开' if i['state']=='open' and was['state']=='closed' else '有更新')
      lines.append(f"  {kind} {i['kind']} #{n}：{i['title'][:90]}\n  {i['html_url']}")
   else:
    for i in open_issues[:5]:lines.append(f"  当前 Issue #{i['number']}：{i['title'][:90]}\n  {i['html_url']}")
    if len(open_issues)>5:lines.append(f'  另有 {len(open_issues)-5} 个未关闭 Issue，详见本地日报')
  except Exception as e:errors.append(name+'：'+str(e))
 current={r['full_name'] for r in repos}
 for missing in set(new['repos'])-current:
  lines.append('• 仓库不再公开或已移除：'+missing);del new['repos'][missing]
 if initial:lines.insert(0,'首次建立公开仓库基线；后续报告净增减和 Issue/PR 更新。')
 return {'lines':lines,'errors':errors,'repos':len(repos)},new

def growth_alert(old,current,threshold):return old is not None and current-old>=threshold*GIB

def storage_check(config,previous,scan=None):
 watched={item['path'] for item in config['storage']}
 new=copy.deepcopy({p:v for p,v in (previous or {}).items() if p in watched});lines=[];errors=[];alerts=[]
 for item in config['storage']:
  path=item['path']
  try:
   if not os.path.isdir(path):raise RuntimeError('目录不存在')
   if item.get('require_mount') and not os.path.ismount(path):raise RuntimeError('磁盘未挂载，未更新基线')
   if scan:values=scan(path)
   else:
    depth=2 if item.get('detail_paths') else 1
    p=subprocess.run(['sudo','-n','/usr/bin/ionice','-c','3','/usr/bin/du','-x','-B1','--max-depth='+str(depth),path],capture_output=True,text=True,timeout=240)
    if p.returncode:raise RuntimeError('目录统计失败，未更新基线')
    values={line.split('\t',1)[1]:int(line.split('\t',1)[0]) for line in p.stdout.splitlines() if '\t' in line}
   directory_total=values[path];disk=os.statvfs(path);free=disk.f_bavail*disk.f_frsize;capacity=disk.f_blocks*disk.f_frsize
   used=(disk.f_blocks-disk.f_bfree)*disk.f_frsize
   total=used if item.get('usage_source')=='filesystem' else directory_total
   # Compare only immediate children; details are nested inside their parent, never added twice.
   children={p:size for p,size in values.items() if p==path or os.path.dirname(p.rstrip('/'))==path.rstrip('/') or (path=='/' and os.path.dirname(p.rstrip('/'))=='/')}
   old=(previous or {}).get(path)
   if old and old.get('usage_source','directory')!=item.get('usage_source','directory'):old=None
   new[path]={'total':total,'directory_total':directory_total,'filesystem_used':used,'filesystem_capacity':capacity,'filesystem_available':free,'usage_source':item.get('usage_source','directory'),'children':children,'details':{p:values[p] for p in item.get('detail_paths',[]) if p in values},'captured_at':datetime.now(timezone.utc).isoformat()}
   diff=total-old['total'] if old else None;label=item.get('label',path)
   lines.append(f'• {label}：'+(f'已用 {total/GIB:.1f} / 总计 {capacity/GIB:.1f} GiB，' if item.get('usage_source')=='filesystem' else f'{total/GIB:.1f} GiB，')+(f'较上次 {diff/GIB:+.1f} GiB' if old else '首次建立基线')+f'，可用 {free/GIB:.1f} GiB')
   if item.get('usage_source')=='filesystem':
    largest=sorted(((p,size) for p,size in children.items() if p!=path),key=lambda x:x[1],reverse=True)[:item.get('top_directory_count',3)]
    lines.append('  根目录主要占用：'+'；'.join(f'{p} {size/GIB:.1f} GiB' for p,size in largest))
   for detail in item.get('detail_paths',[]):
    if detail not in values:errors.append(detail+'：子目录明细缺失')
    elif item.get('show_detail_paths',True):lines.append(f'  其中 {detail}：{values[detail]/GIB:.1f} GiB（已包含在根目录占用中）')
   if old:
    deltas=sorted([(p,size-old.get('children',{}).get(p,0)) for p,size in children.items() if p!=path],key=lambda x:x[1],reverse=True)
    if growth_alert(old['total'],total,item['alert_growth_gib']) or any(d>=item['alert_growth_gib']*GIB for _,d in deltas):
     alerts.append(path);lines.append(f"  ⚠ 增长达到 {item['alert_growth_gib']} GiB 阈值")
     for p,d in deltas[:3]:
      if d>0:lines.append(f'  {p}：+{d/GIB:.1f} GiB')
  except (Exception,subprocess.TimeoutExpired) as e:errors.append(path+'：'+str(e))
 return {'lines':lines,'errors':errors,'alerts':alerts},new

def day_bounds(now,tz):
 local=now.astimezone(tz);end=local.replace(hour=0,minute=0,second=0,microsecond=0);return end-timedelta(days=1),end

def transmission_read(connection,config):
 raw=connection.execute('select value from systemconfig where key=?',('Downloaders',)).fetchone()
 if not raw:raise RuntimeError('MoviePilot未配置下载器')
 entries=json.loads(raw[0]);entry=next((e for e in entries if e.get('enabled') and str(e.get('type','')).lower()=='transmission'),None)
 if not entry:raise RuntimeError('没有启用的Transmission下载器')
 c=entry['config'];auth=base64.b64encode((str(c.get('username',''))+':'+str(c.get('password',''))).encode()).decode()
 body=json.dumps({'method':'torrent-get','arguments':{'fields':['id','hashString','name','addedDate','doneDate','percentDone','totalSize','downloadDir','files']}}).encode();headers={'Authorization':'Basic '+auth,'Content-Type':'application/json'}
 for _ in range(2):
  req=urllib.request.Request(config['transmission_rpc'],data=body,headers=headers)
  try:
   with urllib.request.urlopen(req,timeout=20) as response:result=json.load(response)
   if result.get('result')!='success':raise RuntimeError('Transmission只读查询失败')
   return result['arguments']['torrents']
  except urllib.error.HTTPError as e:
   if e.code==409:
    headers['X-Transmission-Session-Id']=e.headers['X-Transmission-Session-Id'];continue
   raise RuntimeError('Transmission只读查询 HTTP '+str(e.code)) from None
 raise RuntimeError('Transmission会话协商失败')

def movie_check(config,now,torrents_fetch=transmission_read):
 tz=ZoneInfo(config['timezone']);start,end=day_bounds(now,tz);lo=start.strftime('%Y-%m-%d %H:%M:%S');hi=end.strftime('%Y-%m-%d %H:%M:%S')
 c=sqlite3.connect('file:'+config['moviepilot_db']+'?mode=ro',uri=True,timeout=15);c.row_factory=sqlite3.Row;c.execute('PRAGMA query_only=ON')
 try:
  with c:
   downloads=[dict(r) for r in c.execute('select id,title,seasons,episodes,download_hash,date from downloadhistory where date>=? and date<? order by date',(lo,hi))]
   transfers=[dict(r) for r in c.execute('select id,title,seasons,episodes,dest,status,date,download_hash from transferhistory where date>=? and date<? order by date',(lo,hi))]
   hashes={str(r[0]).lower() for r in c.execute('select download_hash from downloadhistory where download_hash is not null')}
  lines=[f'统计区间：{start:%m-%d} 00:00—{end:%m-%d} 00:00（北京时间）',f'新增下载任务 {len(downloads)} 个；成功整理记录 {sum(bool(t["status"]) for t in transfers)} 条，失败 {sum(not bool(t["status"]) for t in transfers)} 条。'];errors=[]
  for d in downloads[:6]:lines.append('• 新增任务：'+str(d['title'])+' '+str(d.get('seasons') or '')+str(d.get('episodes') or ''))
  # Downloader completion times distinguish completed downloads from newly added tasks.
  completed=[]
  try:
   torrents=torrents_fetch(c,config)
   # Match hashes against MP history; unrelated manual downloads are excluded.
   for t in torrents:
    if str(t.get('hashString','')).lower() not in hashes:continue
    if start.timestamp()<=t.get('doneDate',0)<end.timestamp() and t.get('percentDone',0)>=1:
     completed.append({'name':t['name'],'size':t.get('totalSize',0),'files':len(t.get('files',[])),'doneDate':t['doneDate']})
   lines.append(f'下载器保留任务中，昨日完成 {len(completed)} 个 MoviePilot 任务。')
   for t in completed[:6]:lines.append(f"• 已完成：{t['name'][:100]}（{t['size']/GIB:.2f} GiB，{t['files']} 个文件）")
  except Exception as e:errors.append(str(e)+'；完成情况仅能参考成功整理记录')
  for t in [t for t in transfers if t['status']][:6]:lines.append('• 成功整理：'+t['title']+' '+str(t.get('seasons') or '')+str(t.get('episodes') or ''))
  if len(downloads)>6 or len(completed)>6 or len(transfers)>6:lines.append('更多条目见本地完整日报。')
  return {'lines':lines,'errors':errors,'downloads':downloads,'transfers':transfers,'completed':completed,'period':[lo,hi]}
 finally:c.close()
