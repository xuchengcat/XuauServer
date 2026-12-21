import unittest,sys,json,tempfile,sqlite3
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from datetime import datetime
from zoneinfo import ZoneInfo
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'jobs/daily-check'))
from checks import github_check,day_bounds,growth_alert,movie_check,storage_check,GIB

class ChecksTest(unittest.TestCase):
 def test_github_stars_issue_and_pr_separate(self):
  def fetch(path):
   if path.startswith('/users/'):return [{'full_name':'x/test','html_url':'https://github.com/x/test','stargazers_count':3,'forks_count':2}]
   return [{'number':1,'title':'bug','state':'closed','updated_at':'new','comments':1,'html_url':'url'},{'number':2,'title':'pr','state':'open','updated_at':'new','comments':0,'html_url':'url','pull_request':{}}]
  old={'repos':{'x/test':{'counts':{'stargazers_count':1,'forks_count':2},'issues':{'1':{'number':1,'title':'bug','state':'open','updated_at':'old','comments':0,'kind':'Issue'}}}}}
  result,new=github_check({'github_user':'x'},old,fetch)
  text='\n'.join(result['lines']);self.assertIn('Star 3（+2）',text);self.assertIn('Issue 0 / PR 1',text);self.assertIn('已关闭 Issue #1',text);self.assertEqual(old['repos']['x/test']['counts']['stargazers_count'],1)
 def test_failure_keeps_baseline(self):
  old={'repos':{'x/test':{'counts':{'stargazers_count':5},'issues':{}}}}
  def fetch(path):
   if path.startswith('/users/'):return [{'full_name':'x/test','html_url':'url'}]
   raise RuntimeError('offline')
  result,new=github_check({'github_user':'x'},old,fetch);self.assertTrue(result['errors']);self.assertEqual(new,old)
 def test_growth_threshold(self):
  self.assertFalse(growth_alert(None,100*GIB,5));self.assertFalse(growth_alert(10*GIB,14*GIB,5));self.assertTrue(growth_alert(10*GIB,15*GIB,5));self.assertFalse(growth_alert(20*GIB,10*GIB,5))
 def test_root_uses_ssd_usage_and_does_not_double_count_sdd(self):
  config={'storage':[{'path':'/','usage_source':'filesystem','detail_paths':['/mnt/SDD128G'],'alert_growth_gib':5}]}
  disk=SimpleNamespace(f_blocks=500,f_bfree=300,f_bavail=290,f_frsize=GIB)
  values={'/':180*GIB,'/mnt':80*GIB,'/mnt/SDD128G':79*GIB,'/var':50*GIB}
  with patch('checks.os.statvfs',return_value=disk):r,state=storage_check(config,{'/mnt/SDD128G':{'total':79*GIB}},lambda _:values)
  self.assertFalse(r['errors']);self.assertEqual(state['/']['total'],200*GIB);self.assertEqual(state['/']['directory_total'],180*GIB)
  self.assertNotIn('/mnt/SDD128G',state);self.assertNotIn('/mnt/SDD128G',state['/']['children']);self.assertEqual(state['/']['details']['/mnt/SDD128G'],79*GIB)
  self.assertIn('已包含在根目录占用中','\n'.join(r['lines']));self.assertEqual(r['alerts'],[])
 def test_root_summary_only_top_three(self):
  config={'storage':[{'path':'/','usage_source':'filesystem','detail_paths':['/mnt/SDD128G'],'show_detail_paths':False,'top_directory_count':3,'alert_growth_gib':5}]}
  values={'/':200*GIB,'/var':95*GIB,'/mnt':80*GIB,'/home':21*GIB,'/usr':4*GIB,'/mnt/SDD128G':79*GIB}
  r,state=storage_check(config,{},lambda _:values);text='\n'.join(r['lines'])
  self.assertFalse(r['errors']);self.assertIn('/var 95.0',text);self.assertIn('/mnt 80.0',text);self.assertIn('/home 21.0',text)
  self.assertNotIn('/usr',text);self.assertNotIn('/mnt/SDD128G',text);self.assertIn('/mnt/SDD128G',state['/']['details'])
 def test_beijing_yesterday(self):
  a,b=day_bounds(datetime.fromisoformat('2026-12-01T00:10:00+08:00'),ZoneInfo('Asia/Shanghai'));self.assertEqual(str(a),'2026-11-30 00:00:00+08:00');self.assertEqual(b.timestamp()-a.timestamp(),86400)
 def test_download_completion_and_boundaries(self):
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'db';c=sqlite3.connect(p);c.executescript('create table downloadhistory(id,title,seasons,episodes,download_hash,date,torrent_name);create table transferhistory(id,title,seasons,episodes,dest,status,date,download_hash);');c.executemany('insert into downloadhistory values(?,?,?,?,?,?,?)',[(1,'yesterday','','','abc','2026-11-30 00:00:00','task'),(2,'today','','','def','2026-12-01 00:00:00','task2')]);c.commit();c.close()
   now=datetime.fromisoformat('2026-12-01T08:00:00+08:00');start,end=day_bounds(now,ZoneInfo('Asia/Shanghai'))
   def fetch(*_):return [{'name':'task','hashString':'ABC','doneDate':start.timestamp()+20,'percentDone':1,'files':[{}],'totalSize':GIB},{'name':'task2','hashString':'def','doneDate':end.timestamp(),'percentDone':1,'files':[]},{'name':'unrelated','hashString':'zzz','doneDate':start.timestamp()+30,'percentDone':1}]
   r=movie_check({'timezone':'Asia/Shanghai','moviepilot_db':str(p)},now,fetch);self.assertEqual(len(r['downloads']),1);self.assertEqual(len(r['completed']),1);self.assertEqual(r['completed'][0]['name'],'task')

if __name__=='__main__':unittest.main()
