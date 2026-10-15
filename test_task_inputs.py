import tempfile,threading,time,unittest
from artifacts import TEXT_INPUTS
from server import Studio,Problem

class Native:
 stages=frozenset(TEXT_INPUTS)
 def __init__(self):self.started=threading.Event();self.release=threading.Event()
 def public_config(self):return {'model':'test-native'}
 def generate(self,task,p):
  self.started.set();self.release.wait(5)
  return {'scenes':[{'id':'station','name':'车站','description':'夜晚'}]}, {'provider':'test-native','model':'test-native','usage':{}}

class InputTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.native=Native();self.studio=Studio(self.tmp.name,vllm=self.native);self.pid=self.studio.project('test','story')['id'];self.studio.artifact(self.pid,'script',{'episodes':[{'title':'一','text':'车站故事'}]})
 def tearDown(self):self.native.release.set();self.studio.pool.shutdown();self.studio.db.close();self.tmp.cleanup()
 def start(self):
  t=self.studio.enqueue(self.pid,'scenes');self.assertTrue(self.native.started.wait(5));return t['id']
 def wait(self,tid):
  end=time.monotonic()+5
  while time.monotonic()<end:
   t=self.studio.get('task',tid)
   if t['status'] not in ('queued','running'):return t
   time.sleep(.02)
  self.fail('timeout')
 def characters(self):return self.studio.artifact(self.pid,'characters',{'characters':[{'id':'lin','name':'小林','description':'红衣'}]})
 def test_unrelated_approval_during_generation_does_not_stale_scene(self):
  tid=self.start();self.characters();self.native.release.set();self.assertEqual(self.wait(tid)['status'],'awaiting_approval');self.studio.approve(tid);self.assertEqual(self.studio.get('task',tid)['status'],'succeeded')
 def test_unrelated_approval_while_awaiting_keeps_scene_approvable(self):
  tid=self.start();self.native.release.set();self.wait(tid);self.characters();self.assertEqual(self.studio.get('task',tid)['status'],'awaiting_approval');self.studio.approve(tid)
 def test_script_change_during_generation_still_rejects_old_scene(self):
  tid=self.start();self.studio.artifact(self.pid,'script',{'episodes':[{'title':'一','text':'新故事'}]});self.native.release.set();self.assertEqual(self.wait(tid)['status'],'stale')
 def test_script_change_while_awaiting_stales_scene(self):
  tid=self.start();self.native.release.set();self.wait(tid);self.studio.artifact(self.pid,'script',{'episodes':[{'title':'一','text':'新故事'}]});self.assertEqual(self.studio.get('task',tid)['status'],'stale')
  with self.assertRaises(Problem):self.studio.approve(tid)
 def test_relevant_message_change_even_without_revision_is_detected(self):
  tid=self.start();self.native.release.set();self.wait(tid)
  with self.studio.lock:
   p=self.studio.get('project',self.pid);p['messages'].append({'id':'new-message','agentId':'scene','text':'改成白天'});self.studio.put('project',self.pid,p);self.studio.invalidate_pending(p)
  self.assertEqual(self.studio.get('task',tid)['status'],'stale')
 def test_unrelated_message_does_not_stale_scene(self):
  tid=self.start();self.native.release.set();self.wait(tid)
  with self.studio.lock:
   p=self.studio.get('project',self.pid);p['messages'].append({'id':'character-message','agentId':'character','text':'改衣服'});self.studio.put('project',self.pid,p);self.studio.invalidate_pending(p)
  self.assertEqual(self.studio.get('task',tid)['status'],'awaiting_approval')
 def test_storyboard_readiness_reports_exact_missing_profiles(self):
  p=self.studio.project_state(self.studio.get('project',self.pid));r=p['stageReadiness']['storyboard'];self.assertFalse(r['ready']);self.assertEqual(r['blockingStages'],['characters','scenes'])
  self.characters();p=self.studio.project_state(self.studio.get('project',self.pid));self.assertEqual(p['stageReadiness']['storyboard']['blockingStages'],['scenes'])

if __name__=='__main__':unittest.main(verbosity=2)
