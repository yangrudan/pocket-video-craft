import copy,json,tempfile,threading,time,unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from comfy_adapter import ComfyAdapter
from server import Studio
from errors import Problem

class ComfyHandler(BaseHTTPRequestHandler):
 def log_message(self,*a):pass
 def reply(self,v,status=200):
  raw=json.dumps(v).encode();self.send_response(status);self.end_headers();self.wfile.write(raw)
 def do_GET(self):
  s=self.server
  if self.path=='/object_info':return self.reply(s.info)
  if self.path.startswith('/history/'):
   pid=self.path.rsplit('/',1)[1]
   if s.waiting:return self.reply({})
   return self.reply({pid:{'status':{'completed':True,'status_str':'success'},'outputs':{'other':{'images':[{'filename':'wrong.mp4','type':'output'}]},'92':{'images':[{'filename':'clip.mp4','subfolder':'video','type':'output'}]}}}})
  if self.path.startswith('/view?'):
   self.send_response(200);self.end_headers();return self.wfile.write(b'\x00\x00\x00\x18ftypisom'+b'\x00'*30)
  self.reply({},404)
 def do_POST(self):
  s=self.server;raw=self.rfile.read(int(self.headers['Content-Length']))
  if self.path=='/upload/image':s.uploads.append(raw);return self.reply({'name':'reference.png','subfolder':'','type':'input'})
  if self.path=='/prompt':
   s.calls.append(json.loads(raw))
   if s.fail_at==len(s.calls):return self.reply({'error':'bad node'},400)
   return self.reply({'prompt_id':'p-'+str(len(s.calls))})
  self.reply({},404)

class ComfyTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.http=ThreadingHTTPServer(('127.0.0.1',0),ComfyHandler);self.http.calls=[];self.http.uploads=[];self.http.waiting=False;self.http.fail_at=0
  threading.Thread(target=self.http.serve_forever,daemon=True).start();self.adapter=ComfyAdapter('http://127.0.0.1:'+str(self.http.server_port))
  self.http.info={v['class_type']:{'input':{'required':{k:['STRING'] for k in v['inputs']},'optional':{}}} for v in self.adapter.template.values()};self.http.info['MiniMaxH3ImageToVideo']['input']['optional']={'first_frame':['IMAGE'],'last_frame':['IMAGE']}
  self.adapter.discover();self.studio=Studio(self.temp.name,video=self.adapter);self.pid=self.studio.project('clip','corgi')['id']
  for stage,value in [('script',{'episodes':[{'title':'one','text':'corgi'}]}),('characters',{'characters':[]}),('scenes',{'scenes':[]}),('storyboard',{'shots':[{'id':'a','episode':1,'description':'a corgi','duration':5},{'id':'b','episode':1,'description':'puppies','duration':5}]})]:self.studio.artifact(self.pid,stage,value)
 def tearDown(self):
  self.http.waiting=False;self.studio.pool.shutdown();self.studio.db.close();self.http.shutdown();self.http.server_close();self.temp.cleanup()
 def wait(self,tid):
  end=time.monotonic()+5
  while time.monotonic()<end:
   t=self.studio.get('task',tid)
   if t['status'] not in ('queued','running'):return t
   time.sleep(.01)
  self.fail('timeout')
 def image(self):return self.studio.save_media_bytes(b'\x89PNG\r\n\x1a\n'+b'\x00\x00\x00\rIHDR'+(64).to_bytes(4,'big')*2+b'\x00'*20)
 def test_public_task_submission_download_approval_and_partial_redo(self):
  t=self.studio.enqueue(self.pid,'video');t=self.wait(t['id']);self.assertEqual(t['status'],'awaiting_approval');self.assertEqual(len(t['result']['files']),2);self.studio.approve(t['id'])
  old=self.studio.get('project',self.pid)['artifacts']['video']['value']['files'];second=old[1]['path']
  t=self.wait(self.studio.enqueue(self.pid,'video',shot_id='a')['id']);self.studio.approve(t['id']);files=self.studio.get('project',self.pid)['artifacts']['video']['value']['files'];self.assertEqual(next(f for f in files if f['shotId']=='b')['path'],second)
  graph=self.http.calls[0]['prompt'];self.assertEqual(graph['131']['inputs']['length'],124);self.assertEqual(graph['134']['inputs']['lora_name'],self.adapter.lora);self.assertEqual(graph['92']['inputs']['format'],'mp4')
 def test_selected_video_batch_keeps_approved_unselected_clip(self):
  first=self.wait(self.studio.enqueue(self.pid,'video',shot_id='a')['id']);self.studio.approve(first['id']);path=first['result']['files'][0]['path']
  second=self.wait(self.studio.enqueue(self.pid,'video',options={'shotIds':['b']})['id']);self.studio.approve(second['id']);files=second['result']['files'];self.assertEqual(len(files),2);self.assertEqual(next(f['path'] for f in files if f['shotId']=='a'),path);self.assertEqual(len(self.http.calls),2)
 def test_first_last_frames_upload_and_graph_links(self):
  image=self.image();opts={'frameMode':'custom','frames':{'a':{'first':image['path'],'last':image['path']}}};t=self.wait(self.studio.enqueue(self.pid,'video',shot_id='a',options=opts)['id']);self.assertEqual(t['status'],'awaiting_approval');self.assertEqual(len(self.http.uploads),2)
  g=self.http.calls[0]['prompt'];self.assertIn('One continuous shot',g['131']['inputs']['prompt']);self.assertEqual(g['131']['inputs']['first_frame'],['studio_first',0]);self.assertEqual(g['131']['inputs']['last_frame'],['studio_last',0]);self.assertEqual(t['generation']['runs'][0]['referenceFrames']['first']['sha256'],image['sha256'])
 def test_completed_video_stales_when_reference_or_sound_changes(self):
  t=self.wait(self.studio.enqueue(self.pid,'video')['id']);self.studio.approve(t['id']);image=self.image();self.studio.artifact(self.pid,'storyboard_images',{'files':[{'shotId':'a',**image}]});self.assertTrue(self.studio.get('project',self.pid)['artifacts']['video']['stale'])
  t=self.wait(self.studio.enqueue(self.pid,'video')['id']);self.studio.approve(t['id']);self.studio.artifact(self.pid,'sound',{'notes':'new music'});self.assertTrue(self.studio.get('project',self.pid)['artifacts']['video']['stale'])

 def test_empty_shot_anchors_both_frames_without_global_cast_context(self):
  p=self.studio.get('project',self.pid);board=p['artifacts']['storyboard']['value']
  board=copy.deepcopy(board);board['shots'][0]['characterIds']=[];board['shots'][0]['characterStates']={};self.studio.artifact(self.pid,'storyboard',board)
  image=self.image();self.studio.artifact(self.pid,'storyboard_images',{'files':[{'shotId':'a',**image}]});p=self.studio.get('project',self.pid)
  job=self.adapter.plan({'shotId':'a','options':self.adapter.options({'frameMode':'storyboard'},p),'instruction':''},p)[0]
  self.assertEqual(job['frames'],{'first':image['path'],'last':image['path']});self.assertIn('no people',job['prompt'])
 def test_selected_video_prompt_replacement_preserves_explicit_input(self):
  t=self.wait(self.studio.enqueue(self.pid,'video',shot_id='a',instruction='One continuous shot of the exact reference subjects blinking.',options={'promptMode':'replace'})['id']);self.assertEqual(t['status'],'awaiting_approval')
  prompt=self.http.calls[0]['prompt']['131']['inputs']['prompt'];self.assertIn('exact reference subjects blinking',prompt);self.assertNotIn('a corgi',prompt)
  self.studio.cancel(t['id'])
  with self.assertRaises(Problem):self.studio.enqueue(self.pid,'video',instruction='Full description',options={'promptMode':'replace'})

 def test_missing_storyboard_frame_rejected_before_submission(self):
  with self.assertRaises(Problem):self.studio.enqueue(self.pid,'video',options={'frameMode':'storyboard'})
  self.assertEqual(self.http.calls,[])
 def test_unknown_frame_and_missing_local_file_rejected(self):
  for value in [{'frameMode':'custom','frames':{'foreign':{'first':'media/'+'a'*32+'.png'}}},{'frameMode':'custom','frames':{'a':{'first':'media/'+'a'*32+'.png'}}}]:
   with self.assertRaises(Problem):self.studio.enqueue(self.pid,'video',shot_id='a',options=value)
  self.assertEqual(self.http.calls,[])
 def test_cancel_stops_accepting_without_global_interrupt_or_resubmission(self):
  self.http.waiting=True;t=self.studio.enqueue(self.pid,'video',shot_id='a')
  end=time.monotonic()+5
  while not self.http.calls and time.monotonic()<end:time.sleep(.01)
  self.studio.cancel(t['id']);time.sleep(.3);self.assertEqual(self.studio.get('task',t['id'])['status'],'cancelled');self.assertEqual(len(self.http.calls),1)
 def test_failure_retains_completed_clip_and_does_not_replay(self):
  self.http.fail_at=2;t=self.wait(self.studio.enqueue(self.pid,'video')['id']);self.assertEqual(t['status'],'failed');self.assertEqual(len(t['result']['files']),1);self.assertEqual(len(self.http.calls),2);self.assertEqual(t['generation']['runs'][-1]['remoteOutcome'],'unknown')
 def test_storyboard_change_rejects_old_approval(self):
  t=self.wait(self.studio.enqueue(self.pid,'video',shot_id='a')['id']);p=self.studio.get('project',self.pid);value=copy.deepcopy(p['artifacts']['storyboard']['value']);value['shots'][0]['description']='changed';self.studio.artifact(self.pid,'storyboard',value);self.assertEqual(self.studio.get('task',t['id'])['status'],'stale')
  with self.assertRaises(Problem):self.studio.approve(t['id'])
 def test_model_node_and_frame_contract_required(self):
  del self.http.info['MiniMaxH3ImageToVideo']['input']['optional']['last_frame']
  with self.assertRaises(Problem):self.adapter.discover()
 def test_video_audio_uses_only_current_shot_cue(self):
  self.studio.artifact(self.pid,'sound',{'notes':'Gentle music.','cues':[{'shotId':'a','description':'Adult dog barks.'},{'shotId':'b','description':'Newborn puppies whimper.'}]});p=self.studio.get('project',self.pid);job=self.adapter.plan({'shotId':'a','options':self.adapter.options({},p),'instruction':''},p)[0];self.assertIn('Adult dog barks.',job['prompt']);self.assertNotIn('Newborn puppies',job['prompt'])
 def test_parameter_bounds_and_length_grid(self):
  p=self.studio.get('project',self.pid)
  for opts in [{'width':769},{'steps':9},{'seed':-1},{'frameMode':'bad'},{'shotIds':[]},{'shotIds':['unknown']},{'shotIds':['a','a']}]:
   with self.assertRaises(Problem):self.adapter.options(opts,p)
  p['artifacts']['storyboard']['value']['shots'][0]['duration']=15
  task={'shotId':'a','options':self.adapter.options({},p),'instruction':''};self.assertEqual(self.adapter.plan(task,p)[0]['length'],362)

if __name__=='__main__':unittest.main(verbosity=2)
