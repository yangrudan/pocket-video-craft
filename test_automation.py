"""Real local HTTP adapters and FFmpeg; provider responses are explicit fixtures."""
import copy,json,subprocess,tempfile,threading,time,unittest,urllib.request,urllib.error
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer as HTTPServer
from server import Studio,Handler,ThreadingHTTPServer
from vllm_adapter import VllmAdapter
from zimage_adapter import ZImageAdapter
from comfy_adapter import ComfyAdapter
from automation import ORDER
from errors import Problem
from test_zimage import png

TEXT={
 'direction':{'style':'漫画','ratio':'16:9','notes':''},
 'script':{'episodes':[{'title':'第一集','text':'小狗先奔跑，随后休息。'}]},
 'characters':{'characters':[{'id':'c','name':'小狗','description':'金黄色小狗','states':[{'id':'early','name':'前期','description':'精神充沛'},{'id':'late','name':'后期','description':'疲惫休息'}]}]},
 'scenes':{'scenes':[{'id':'room','name':'房间','description':'空房间'}]},
 'storyboard':{'shots':[{'id':'a','episode':1,'description':'小狗奔跑','duration':.5,'characterIds':['c'],'characterStates':{'c':'early'},'sceneId':'room','dialogue':''},{'id':'b','episode':1,'description':'小狗休息','duration':.5,'characterIds':['c'],'characterStates':{'c':'late'},'sceneId':'room','dialogue':''}]},
 'sound':{'notes':'轻柔配乐','cues':[]},
}

class AutomationTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.media_tmp=tempfile.TemporaryDirectory();path=Path(cls.media_tmp.name)/'fixture.mp4'
  subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-f','lavfi','-i','color=c=blue:s=64x64:d=0.5','-c:v','libx264','-pix_fmt','yuv420p',str(path)],check=True,timeout=20)
  cls.video_bytes=path.read_bytes()
 @classmethod
 def tearDownClass(cls):cls.media_tmp.cleanup()
 def setUp(self):
  owner=self;self.calls=[];self.text=copy.deepcopy(TEXT);self.fail_stage=None;self.block_stage=None;self.entered=threading.Event();self.release=threading.Event();self.image_sizes={};self.video_count=0
  class Provider(BaseHTTPRequestHandler):
   def log_message(self,*args):pass
   def send(self,value,mime='application/json',status=200):
    raw=json.dumps(value).encode() if mime=='application/json' else value
    self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
   def do_GET(self):
    path=self.path
    if path=='/v1/models':return self.send({'data':[{'id':'qwen27b'}]})
    if path=='/config':return self.send({'version':'5.14.0','api_prefix':'/gradio_api'})
    if path=='/gradio_api/info':return self.send({'named_endpoints':{'/predict':{'parameters':[{'parameter_name':k} for k in ('prompt','height','width','steps','seed')],'returns':[{'component':'Image'}]}}})
    if path=='/object_info':return self.send(owner.info)
    if path.startswith('/gradio_api/call/predict/'):
     n=path.rsplit('/',1)[1];raw='event: complete\ndata: '+json.dumps([{'path':'/tmp/'+n+'.png','meta':{'_type':'gradio.FileData'}}])+'\n\n';return self.send(raw.encode(),'text/event-stream')
    if path.startswith('/gradio_api/file='):
     n=path.rsplit('/',1)[1].split('.')[0];w,h=owner.image_sizes[n];return self.send(png(w,h),'image/png')
    if path.startswith('/history/'):return self.send({path.rsplit('/',1)[1]:{'status':{'completed':True,'status_str':'success'},'outputs':{'92':{'images':[{'filename':'clip.mp4','type':'output'}]}}}})
    if path.startswith('/view?'):return self.send(owner.video_bytes,'video/mp4')
    self.send({},status=404)
   def do_POST(self):
    if self.path=='/upload/image':
     self.rfile.read(int(self.headers['Content-Length']));return self.send({'name':'reference.png','subfolder':'','type':'input'})
    body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
    if self.path=='/v1/chat/completions':
     stage=body['response_format']['json_schema']['name'].removeprefix('studio_');owner.calls.append((stage,body))
     if owner.block_stage==stage:owner.entered.set();owner.release.wait(15)
     if owner.fail_stage==stage:return self.send({'error':{'message':'fixture failure'}},status=500)
     return self.send({'id':'fixture-'+stage,'choices':[{'finish_reason':'stop','message':{'content':json.dumps(owner.text[stage])}}],'usage':{'prompt_tokens':10,'completion_tokens':10}})
    if self.path=='/gradio_api/call/predict':
     owner.calls.append(('image',body));n=str(len(owner.image_sizes)+1);owner.image_sizes[n]=(body['data'][2],body['data'][1]);return self.send({'event_id':n})
    if self.path=='/prompt':owner.calls.append(('video',body));owner.video_count+=1;return self.send({'prompt_id':'fixture-'+str(owner.video_count)})
    self.send({},status=404)
  self.provider=HTTPServer(('127.0.0.1',0),Provider);threading.Thread(target=self.provider.serve_forever,daemon=True).start();url='http://127.0.0.1:'+str(self.provider.server_port)
  self.vllm=VllmAdapter(url);self.image=ZImageAdapter(url);self.video=ComfyAdapter(url)
  self.info={v['class_type']:{'input':{'required':{k:['STRING'] for k in v['inputs']},'optional':{}}} for v in self.video.template.values()};self.info['MiniMaxH3ImageToVideo']['input']['optional']={'first_frame':['IMAGE'],'last_frame':['IMAGE']}
  self.vllm.discover();self.image.discover();self.video.discover();self.tmp=tempfile.TemporaryDirectory()
  self.studio=Studio(self.tmp.name,vllm=self.vllm,image=self.image,video=self.video);self.pid=self.studio.project('fixture','小狗先跑再休息')['id']
  self.http=ThreadingHTTPServer(('127.0.0.1',0),Handler);self.http.studio=self.studio;threading.Thread(target=self.http.serve_forever,daemon=True).start();self.url='http://127.0.0.1:'+str(self.http.server_port)
 def tearDown(self):
  self.release.set();self.http.shutdown();self.http.server_close();self.studio.pool.shutdown(wait=True);self.studio.db.close();self.provider.shutdown();self.provider.server_close();self.tmp.cleanup()
 def post(self,path,body):
  with urllib.request.urlopen(urllib.request.Request(self.url+'/api/'+path,json.dumps(body).encode(),{'Content-Type':'application/json'}),timeout=20) as r:return json.load(r)
 def start(self,mode='full'):
  return self.post(f'projects/{self.pid}/automation',{'revision':self.studio.get('project',self.pid)['revision'],'mode':mode,'instruction':'漫画，保持角色阶段。'})
 def wait(self,rid):
  end=time.monotonic()+30
  while time.monotonic()<end:
   run=self.studio.get('automation',rid)
   if run['status']!='running':return run
   time.sleep(.02)
  self.fail('automation timeout')
 def test_voice_only_roles_do_not_receive_images_or_global_appearance_instructions(self):
  self.text['characters']['characters'].append({'id':'voice','name':'电话同事','description':'沉稳的画外音','visual':False,'subjectCount':1,'states':[]})
  r=self.wait(self.start(mode='full')['id']);self.assertEqual(r['status'],'succeeded',r['error']);p=self.studio.get('project',self.pid)
  self.assertEqual({f['assetId'] for f in p['artifacts']['character_images']['value']['files']},{'c'})
  images=[t for t in self.studio.list('task') if t['stage'] in ('character_images','scene_images','storyboard_images','video')];self.assertTrue(images);self.assertTrue(all(t['instruction']=='' for t in images))
  with self.assertRaises(Problem) as ctx:self.studio.enqueue(self.pid,'character_images',item_id='voice')
  self.assertEqual(ctx.exception.code,'voice_only_character')
  from artifacts import json_schema,validate
  schema=json_schema('storyboard',p);self.assertNotIn('voice',schema['properties']['shots']['items']['properties']['characterIds']['items']['enum'])
  bad=copy.deepcopy(p['artifacts']['storyboard']['value']);bad['shots'][0]['characterIds'].append('voice')
  with self.assertRaises(Problem):validate('storyboard',bad,p)
 def test_full_public_workflow_all_seven_agents_and_real_ffmpeg(self):
  r=self.wait(self.start()['id']);self.assertEqual(r['status'],'succeeded',r['error']);self.assertEqual(r['index'],len(ORDER))
  tasks=[t for t in self.studio.list('task') if t.get('automationId')==r['id']]
  self.assertEqual({t['agentId'] for t in tasks},{'director','writer','character','scene','animator','sound','editor'})
  self.assertTrue(all(t['status']=='succeeded' for t in tasks));self.assertTrue(all(t.get('approval',{}).get('mode')=='automatic' for t in tasks if t['stage']!='assemble'))
  p=self.studio.get('project',self.pid);self.assertTrue(all(not a['stale'] for a in p['artifacts'].values()));self.assertEqual({f['stateId'] for f in p['artifacts']['character_images']['value']['files']},{'early','late'})
  self.assertEqual(len(p['artifacts']['storyboard_images']['value']['files']),2);self.assertEqual(len(p['artifacts']['video']['value']['files']),2)
  movie=Path(self.tmp.name)/p['artifacts']['assemble']['value']['path'];probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_format','-of','json',str(movie)]));self.assertAlmostEqual(float(probe['format']['duration']),1,delta=.2)
  before=len(self.calls);rerun=self.wait(self.start()['id']);self.assertEqual(rerun['status'],'succeeded');self.assertEqual(rerun['taskIds'],[]);self.assertEqual(len(self.calls),before)
  summary=self.studio.snapshot('workspace')['automations'];self.assertEqual(len(summary),1);self.assertNotIn('expectedContext',summary[0]);self.assertNotIn('instruction',summary[0])
  with urllib.request.urlopen(self.url+'/api/automations/'+r['id']) as response:detail=json.load(response)
  self.assertEqual(detail['taskIds'],r['taskIds']);self.assertIn('expectedContext',detail)
 def test_storyboard_only_and_missing_phase_is_filled_without_replacing_other_assets(self):
  r=self.wait(self.start('storyboard')['id']);self.assertEqual(r['status'],'succeeded',r['error']);self.assertEqual(self.video_count,0)
  p=self.studio.get('project',self.pid);value=p['artifacts']['character_images']['value'];keep=next(f for f in value['files'] if f['stateId']=='early');self.studio.artifact(self.pid,'character_images',{'files':[keep]})
  before=len(self.calls);r=self.wait(self.start('storyboard')['id']);self.assertEqual(r['status'],'succeeded',r['error']);self.assertEqual(len(self.calls)-before,1)
  files=self.studio.get('project',self.pid)['artifacts']['character_images']['value']['files'];self.assertIn(keep,files);self.assertEqual(len(files),2)
 def test_failure_stops_without_retry_and_new_run_reuses_completed_work(self):
  self.fail_stage='script';r=self.wait(self.start()['id']);self.assertEqual(r['status'],'failed');self.assertIn('fixture failure',r['error']);self.assertEqual([k for k,_ in self.calls],['direction','script'])
  self.fail_stage=None;r=self.wait(self.start('storyboard')['id']);self.assertEqual(r['status'],'succeeded',r['error']);self.assertEqual([k for k,_ in self.calls].count('direction'),1)
 def test_duplicate_manual_queue_and_stopping_blocked_request(self):
  self.block_stage='script';r=self.start();self.assertTrue(self.entered.wait(5))
  with self.assertRaises(urllib.error.HTTPError) as ctx:self.start()
  self.assertEqual(ctx.exception.code,409)
  with self.assertRaises(Problem) as ctx:self.studio.enqueue(self.pid,'direction')
  self.assertEqual(ctx.exception.code,'automation_active')
  self.post('automations/'+r['id']+'/stop',{});self.release.set();self.studio.pool.shutdown(wait=True)
  run=self.studio.get('automation',r['id']);self.assertEqual(run['status'],'cancelled');self.assertNotIn('script',self.studio.get('project',self.pid)['artifacts']);self.assertEqual(len(self.calls),2)
 def test_edit_during_run_preserves_manual_input_and_stops_before_apply(self):
  self.block_stage='script';r=self.start();self.assertTrue(self.entered.wait(5));self.studio.artifact(self.pid,'direction',{'style':'手动改为水彩','ratio':'9:16','notes':''});self.release.set();r=self.wait(r['id']);self.assertEqual(r['status'],'failed');p=self.studio.get('project',self.pid);self.assertEqual(p['artifacts']['direction']['value']['style'],'手动改为水彩');self.assertNotIn('script',p['artifacts']);self.assertEqual(len(self.calls),2)
 def test_agent_change_stops_inflight_result(self):
  self.block_stage='script';r=self.start();self.assertTrue(self.entered.wait(5));self.studio.agent('writer',{'prompt':'updated'});self.release.set();r=self.wait(r['id']);self.assertEqual(r['status'],'failed');self.assertNotIn('script',self.studio.get('project',self.pid)['artifacts'])
 def test_empty_roles_and_scenes_do_not_block_storyboard_images(self):
  self.text['characters']={'characters':[]};self.text['scenes']={'scenes':[]}
  for shot in self.text['storyboard']['shots']:shot.update(characterIds=[],characterStates={},sceneId='')
  r=self.wait(self.start('storyboard')['id']);self.assertEqual(r['status'],'succeeded',r['error']);self.assertEqual(len(self.image_sizes),2)
 def test_preflight_revision_disabled_and_pending_task_have_no_model_calls(self):
  with self.assertRaises(urllib.error.HTTPError):self.post(f'projects/{self.pid}/automation',{'revision':999})
  self.studio.agent('writer',{'enabled':False})
  with self.assertRaises(urllib.error.HTTPError):self.start()
  self.studio.agent('writer',{'enabled':True});self.studio.video=None
  with self.assertRaises(urllib.error.HTTPError):self.start()
  self.assertEqual(self.calls,[])
  with self.studio.lock:self.studio.put('task','pending',{'id':'pending','projectId':self.pid,'status':'awaiting_approval'})
  with self.assertRaises(urllib.error.HTTPError):self.start('storyboard')
  self.assertEqual(self.calls,[])
 def test_restart_interrupts_persistent_run_without_replay(self):
  r=self.wait(self.start('storyboard')['id']);self.studio.pool.shutdown(wait=True)
  with self.studio.lock:
   r.update(status='running');self.studio.put('automation',r['id'],r)
   t=self.studio.get('task',r['taskIds'][0]);t['status']='running';self.studio.put('task',t['id'],t)
  before=len(self.calls);other=Studio(self.tmp.name,vllm=self.vllm,image=self.image,video=self.video)
  try:self.assertEqual(other.get('automation',r['id'])['status'],'interrupted');self.assertEqual(other.get('task',t['id'])['status'],'failed');self.assertEqual(len(self.calls),before)
  finally:other.pool.shutdown();other.db.close()

if __name__=='__main__':unittest.main(verbosity=2)
