import copy,unittest
import test_zimage as zimage_tests
from artifacts import validate,character_profiles,json_schema
from comfy_adapter import ComfyAdapter
from errors import Problem

class CharacterStateTests(unittest.TestCase):
 def setUp(self):
  self.fixture=zimage_tests.ImagesTests();self.fixture.setUp();self.s=self.fixture.s;self.pid=self.fixture.pid
  self.chars={'characters':[{'id':'cargi','name':'Cargi','description':'Golden-yellow corgi with upright ears.','states':[{'id':'before','name':'孕前','description':'Healthy flat abdomen. Solo subject.'},{'id':'pregnant','name':'孕期','description':'Large pregnant belly. Solo subject.'},{'id':'postpartum','name':'产后','description':'Thin and exhausted. Solo subject.'},{'id':'recovery','name':'恢复','description':'Resting and recovering. Solo subject.'}]}]}
  self.s.artifact(self.pid,'characters',self.chars)
  self.board={'shots':[{'id':'one','episode':1,'description':'running in a garden','duration':5,'characterIds':['cargi'],'characterStates':{'cargi':'before'},'sceneId':'s1'}]}
  self.s.artifact(self.pid,'storyboard',self.board)
 def tearDown(self):self.fixture.tearDown()
 def test_role_images_generate_each_phase_and_single_phase_redo_preserves_others(self):
  opts={'width':256,'height':256,'steps':9,'seed':42};task=self.fixture.wait(self.s.enqueue(self.pid,'character_images',options=opts)['id']);self.assertEqual(task['status'],'awaiting_approval',task['error']);self.s.approve(task['id']);files=task['result']['files'];self.assertEqual([f['stateId'] for f in files],['before','pregnant','postpartum','recovery'])
  self.assertNotIn('pregnant',self.fixture.calls[0]['data'][0]);self.assertNotIn('exhausted',self.fixture.calls[0]['data'][0]);old={f['stateId']:f['path'] for f in files}
  task=self.fixture.wait(self.s.enqueue(self.pid,'character_images',item_id='cargi',options={**opts,'stateId':'before'})['id']);self.s.approve(task['id']);new={f['stateId']:f['path'] for f in task['result']['files']};self.assertNotEqual(new['before'],old['before']);self.assertEqual(new['pregnant'],old['pregnant'])
 def test_phase_change_does_not_reapprove_stale_pictures_on_single_redo(self):
  opts={'width':256,'height':256,'steps':9,'seed':42};task=self.fixture.wait(self.s.enqueue(self.pid,'character_images',options=opts)['id']);self.s.approve(task['id'])
  self.s.artifact(self.pid,'characters',self.chars)
  task=self.fixture.wait(self.s.enqueue(self.pid,'character_images',item_id='cargi',options={**opts,'stateId':'before'})['id']);self.assertEqual(task['status'],'awaiting_approval',task['error']);self.assertEqual(len(task['result']['files']),1);self.s.approve(task['id'])
 def test_storyboard_and_video_share_exact_phase_resolution(self):
  p=self.s.get('project',self.pid);self.assertNotIn('pregnant',character_profiles(p,self.board['shots'][0])[0]['description'])
  task={'stage':'storyboard_images','options':self.fixture.adapter.options({},p,'storyboard_images'),'instruction':'','itemId':None,'shotId':None};prompt=self.fixture.adapter.plan(task,p)[0]['prompt'];self.assertIn('flat abdomen',prompt);self.assertNotIn('pregnant',prompt)
  adapter=ComfyAdapter('http://127.0.0.1:1');adapter.available=True;task['options']=adapter.options({},p);prompt=adapter.plan(task,p)[0]['prompt'];self.assertIn('flat abdomen',prompt);self.assertNotIn('exhausted',prompt)
 def test_missing_foreign_or_future_phase_reference_is_explicit_error(self):
  p=self.s.get('project',self.pid)
  for mapping in ({},{'cargi':'unknown'},{'other':'before'}):
   value=copy.deepcopy(self.board);value['shots'][0]['characterStates']=mapping
   with self.assertRaises(Problem):validate('storyboard',value,p)
 def test_phase_image_identity_validation(self):
  p=self.s.get('project',self.pid)
  for state in (None,'unknown'):
   with self.assertRaises(Problem):validate('character_images',{'files':[{'assetId':'cargi','stateId':state,'mimeType':'image/png'}]},p)
 def test_combined_proposal_is_validated_before_any_project_write(self):
  p=self.s.get('project',self.pid);proposal={'id':'proposal','projectId':self.pid,'baseRevision':p['revision'],'status':'pending','characters':self.chars,'storyboard':copy.deepcopy(self.board)};proposal['storyboard']['shots'][0]['characterStates']['cargi']='unknown'
  with self.s.lock:self.s.put('phase_proposal','proposal',proposal)
  with self.assertRaises(Problem):self.s.apply_phase_proposal(self.pid,'proposal',p['revision'])
  self.assertEqual(self.s.get('project',self.pid),p)
  proposal['storyboard']=self.board
  with self.s.lock:self.s.put('phase_proposal','proposal',proposal)
  updated=self.s.apply_phase_proposal(self.pid,'proposal',p['revision']);self.assertEqual(updated['revision'],p['revision']+2);self.assertFalse(updated['artifacts']['storyboard']['stale']);self.assertEqual(self.s.get('phase_proposal','proposal')['status'],'applied')
 def test_group_subject_count_is_preserved_in_character_and_shot_prompts(self):
  chars={'characters':self.chars['characters']+[{'id':'puppies','name':'九只宝宝','description':'Nine newborn corgis.','subjectCount':9,'states':[]}]};self.s.artifact(self.pid,'characters',chars);p=self.s.get('project',self.pid)
  task={'stage':'character_images','itemId':'puppies','shotId':None,'options':self.fixture.adapter.options({},p,'character_images'),'instruction':''};prompt=self.fixture.adapter.plan(task,p)[0]['prompt'];self.assertIn('恰好9个主体',prompt);self.assertNotIn('一个独立角色',prompt)
  shot={'id':'family','characterIds':['puppies']};self.assertIn('主体数量：9',character_profiles(p,shot)[0]['description'])
 def test_duplicate_states_and_schema_choices(self):
  p=self.s.get('project',self.pid);value=copy.deepcopy(self.chars);value['characters'][0]['states'].append(value['characters'][0]['states'][0])
  with self.assertRaises(Problem):validate('characters',value,p)
  schema=json_schema('storyboard',p);choices=schema['properties']['shots']['items']['properties']['characterStates']['properties']['cargi']['enum'];self.assertEqual(choices,['before','pregnant','postpartum','recovery'])

 def test_still_frame_and_video_motion_are_distinct_owned_inputs(self):
  board=copy.deepcopy(self.board);board['shots'][0]['frameDescription']='One dog paused with a paw raised on a garden path.';self.s.artifact(self.pid,'storyboard',board);p=self.s.get('project',self.pid)
  task={'stage':'storyboard_images','options':self.fixture.adapter.options({},p,'storyboard_images'),'instruction':'','itemId':None,'shotId':None}
  prompt=self.fixture.adapter.plan(task,p)[0]['prompt'];self.assertIn(board['shots'][0]['frameDescription'],prompt);self.assertNotIn('running in a garden',prompt)
  adapter=ComfyAdapter('http://127.0.0.1:1');adapter.available=True;task['options']=adapter.options({},p);prompt=adapter.plan(task,p)[0]['prompt'];self.assertIn('running in a garden',prompt);self.assertNotIn('paused with a paw raised',prompt)
 def test_legacy_frame_fallback_and_invalid_explicit_frame(self):
  p=self.s.get('project',self.pid);task={'stage':'storyboard_images','options':self.fixture.adapter.options({},p,'storyboard_images'),'instruction':'','itemId':None,'shotId':None};self.assertIn('running in a garden',self.fixture.adapter.plan(task,p)[0]['prompt'])
  for invalid in (None,42,'','  '):
   value=copy.deepcopy(self.board);value['shots'][0]['frameDescription']=invalid
   with self.assertRaises(Problem):validate('storyboard',value,p)
  schema=json_schema('storyboard',p)['properties']['shots']['items'];self.assertIn('frameDescription',schema['required'])

if __name__=='__main__':unittest.main(verbosity=2)
