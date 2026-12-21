import unittest,sys
from unittest.mock import patch
from pathlib import Path
from datetime import date
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'jobs/daily-check'))
from im_rewards import render,deadline_from,EXCLUDED,discover

class ImRewardsTest(unittest.TestCase):
 def entry(self,**kw):
  return {'id':'1','name':'车窗风景','description':'11月27日-12月15日，赢水晶','deadline':'2026-12-15','article_id':'a','url':'https://example.invalid','rules_hash':'hash','rules_complete':True,**kw}
 def test_new_then_no_change_then_revised_rules(self):
  e=self.entry();lines,active=render([e],{}, {},date(2026,12,2));self.assertIn('【新增】','\n'.join(lines))
  lines,_=render([e],{'topics':active},{},date(2026,12,2));self.assertNotIn('【新增】','\n'.join(lines))
  e['rules_hash']='new';lines,_=render([e],{'topics':active},{},date(2026,12,2));self.assertIn('【规则有变化】','\n'.join(lines))
 def test_completed_community_retains_only_remaining_platform(self):
  known={'1':{'rules_hash':'hash','external':{'小红书':300,'抖音':300},'official_reuse_bonus':300,'participation':{'community_completed':True,'completed_platforms':['小红书']}}}
  lines,_=render([self.entry()],{},known,date(2026,12,2));text='\n'.join(lines)
  self.assertIn('抖音 300水晶',text);self.assertNotIn('小红书 300水晶',text);self.assertNotIn('官方引用另奖',text);self.assertIn('已有社区帖',text)
  known['1']['participation']['completed_platforms'].append('抖音');_,active=render([self.entry()],{},known,date(2026,12,2));self.assertEqual(active,{})
 def test_user_suppression_survives_rule_changes(self):
  known={'1':{'rules_hash':'old','external':{'小红书':500},'participation':{'suppress_reminders':True}}}
  lines,active=render([self.entry()],{},known,date(2026,12,4))
  self.assertEqual(active,{})
  self.assertNotIn('车窗风景','\n'.join(lines))
 def test_expiry_and_stale_verified_rewards(self):
  _,active=render([self.entry(deadline='2026-11-30')],{}, {},date(2026,12,2));self.assertEqual(active,{})
  lines,_=render([self.entry()],{}, {'1':{'rules_hash':'old','external':{'小红书':9999}}},date(2026,12,2));self.assertNotIn('9999','\n'.join(lines));self.assertIn('待人工核对','\n'.join(lines))
 def test_expiry_from_image_rules_even_when_intro_has_no_dates(self):
  def fetch(path):
   if 'topic/detail' in path:return {'topicName':'旧活动','topicDesc':'赢水晶'}
   if 'hottest' in path:return {'blocks':[{'resourceType':260,'accountId':'44546221515210752','id':'old'}]}
   return {'content':'image rules'}
  with patch('im_rewards.request',side_effect=fetch),patch('im_rewards.ocr_article',return_value={'text':'即日起至11月30日，奖励300水晶','hash':'x','complete':True}):
   self.assertIsNone(discover({'id':'1','name':'旧活动'},date(2026,12,2),Path('/tmp'),999999999))
 def test_prose_dates_and_exclusions(self):
  self.assertEqual(deadline_from('11月27日-12月15日，奖励',date(2026,12,2)),'2026-12-15')
  self.assertEqual(deadline_from('即日起至12月31日',date(2026,12,2)),'2026-12-31')
  self.assertIsNone(deadline_from('赢水晶好礼',date(2026,12,2)))
  self.assertTrue(EXCLUDED.search('智己LS8首周体验'));self.assertTrue(EXCLUDED.search('提车日记'))
if __name__=='__main__':unittest.main()
