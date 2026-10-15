import copy,io,json,tempfile,threading,time,unittest
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from PIL import Image,ImageDraw,ImageOps
from errors import Problem
from server import Studio
from qwen_edit_adapter import QwenEditAdapter,png

class EditTests(unittest.TestCase):
 def setUp(self):
  owner=self;self.calls=[];self.uploads={};self.bad_protection=False;self.waiting=False;self.fail_remote=False;self.fail_prompt=False;self.paths=[]
  class Handler(BaseHTTPRequestHandler):
   def log_message(self,*a):pass
   def reply(self,value,status=200,mime='application/json'):
    raw=json.dumps(value).encode() if mime=='application/json' else value;self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
   def do_GET(self):
    owner.paths.append(self.path)
    if self.path=='/object_info':return self.reply(owner.info)
    if self.path.startswith('/history/'):
     if owner.waiting:return self.reply({})
     if owner.fail_remote:return self.reply({'edit-1':{'status':{'completed':False,'status_str':'error','messages':[['execution_error',{'exception_message':'CUDA OOM fixture'}]]}}})
     return self.reply({'edit-1':{'status':{'completed':True,'status_str':'success'},'outputs':{'12':{'images':[{'filename':'final.png','subfolder':'result','type':'output'}]},'19':{'images':[{'filename':'unprotected.png','type':'output'}]}}}})
    if self.path.startswith('/view?'):return self.reply(owner.output,mime='image/png')
    return self.reply({},404)
   def do_POST(self):
    raw=self.rfile.read(int(self.headers['Content-Length']))
    if self.path=='/upload/image':
     msg=BytesParser(policy=default).parsebytes(('Content-Type: '+self.headers['Content-Type']+'\r\nMIME-Version: 1.0\r\n\r\n').encode()+raw);data=next(msg.iter_parts()).get_payload(decode=True);name='renamed-'+str(len(owner.uploads))+'.png';owner.uploads[name]=data;return self.reply({'name':name,'subfolder':'','type':'input'})
    if self.path=='/prompt':
     g=json.loads(raw);owner.calls.append(g)
     if owner.fail_prompt:return self.reply({'error':'reject'},500)
     graph=g['prompt'];src=Image.open(io.BytesIO(owner.uploads[graph['13']['inputs']['image']])).convert('RGBA');mask=ImageOps.invert(Image.open(io.BytesIO(owner.uploads[graph['14']['inputs']['image']])).getchannel('A'));out=Image.composite(Image.new('RGBA',src.size,(10,130,230,255)),src,mask);out.putalpha(src.getchannel('A'))
     if owner.bad_protection:out.putpixel((0,0),(30,40,50,179))
     owner.output=png(out);return self.reply({'prompt_id':'edit-1'})
    return self.reply({},404)
  self.http=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=self.http.serve_forever,daemon=True).start();self.adapter=QwenEditAdapter('http://127.0.0.1:'+str(self.http.server_port));self.info={v['class_type']:{'input':{'required':{k:['STRING'] for k in v['inputs']}}} for v in self.adapter.template.values()};self.adapter.discover();self.tmp=tempfile.TemporaryDirectory();self.studio=Studio(self.tmp.name,image_edit=self.adapter);self.pid=self.studio.project('edit test','test')['id']
  self.studio.artifact(self.pid,'script',{'episodes':[{'title':'one','text':'test'}]});self.studio.artifact(self.pid,'scenes',{'scenes':[{'id':'s1','name':'room','description':'room'},{'id':'s2','name':'garden','description':'garden'}]})
  self.source=self.studio.save_media_bytes(png(Image.new('RGBA',(256,256),(30,40,50,180))),'image/png');other=self.studio.save_media_bytes(png(Image.new('RGBA',(256,256),(60,70,80,255))),'image/png');self.other=other['path'];self.studio.artifact(self.pid,'scene_images',{'files':[{'assetId':'s1',**self.source},{'assetId':'s2',**other}]})
  mask=Image.new('L',(256,256));ImageDraw.Draw(mask).rectangle((80,80,175,175),fill=255);mask.putpixel((79,80),128);self.mask=self.studio.save_media_bytes(png(mask),'image/png')
 def tearDown(self):self.waiting=False;self.studio.pool.shutdown();self.studio.db.close();self.tmp.cleanup();self.http.shutdown();self.http.server_close()
 def wait(self,tid):
  end=time.monotonic()+6
  while time.monotonic()<end:
   t=self.studio.get('task',tid)
   if t['status'] not in ('queued','running'):return t
   time.sleep(.01)
  self.fail('task timeout')
 def opts(self,**extra):return {'provider':'qwen-edit','sourcePath':self.source['path'],'maskPath':self.mask['path'],'seed':'18446744073709551615',**extra}
 def submit(self,**opts):return self.studio.enqueue(self.pid,'scene_images',instruction='把选定区域改为蓝色',item_id='s1',options=self.opts(**opts))
 def test_real_protocol_verification_approval_preserves_other_asset(self):
  t=self.wait(self.submit()['id']);self.assertEqual(t['status'],'awaiting_approval',t['error']);self.assertEqual(len(self.calls),1);g=self.calls[0]['prompt'];self.assertEqual(g['4']['inputs']['resolution'],0);self.assertEqual(g['7']['inputs']['noise_seed'],2**64-1)
  self.assertEqual(g['16']['inputs']['destination'],['13',0]);self.assertEqual(g['12']['inputs']['images'],['20',0]);self.assertTrue(g['13']['inputs']['image'].startswith('renamed-'))
  f=next(f for f in t['result']['files'] if f['assetId']=='s1');proof=f['source']['verification'];self.assertTrue(proof['verified']);self.assertGreater(proof['protectedPixels'],0);self.assertEqual(proof['changedProtectedPixels'],0);self.assertEqual(f['mimeType'],'image/png')
  result=Image.open(Path(self.tmp.name)/f['path']);self.assertEqual(result.getpixel((0,0)),(30,40,50,180));self.assertEqual(result.getpixel((100,100)),(10,130,230,180));self.studio.approve(t['id']);p=self.studio.get('project',self.pid);self.assertEqual(next(f['path'] for f in p['artifacts']['scene_images']['value']['files'] if f['assetId']=='s2'),self.other);self.assertTrue(p['history']);self.assertTrue(all('unprotected.png' not in path for path in self.paths));summary=self.studio.snapshot('workspace');self.assertTrue(summary['imageEditProvider']['available']);self.assertTrue(next(f for f in summary['projects'][0]['artifacts']['scene_images']['value']['files'] if f['assetId']=='s1')['source']['verification']['verified'])
 def test_protected_alpha_change_fails_and_retains_candidate_without_apply(self):
  self.bad_protection=True;t=self.wait(self.submit()['id']);self.assertEqual(t['status'],'failed');self.assertIn('保护区',t['error']);f=t['result']['files'][0];self.assertFalse(f['source']['verification']['verified']);self.assertEqual(f['source']['verification']['changedProtectedPixels'],1);self.assertEqual(t['generation']['runs'][0]['remoteOutcome'],'succeeded');self.assertTrue((Path(self.tmp.name)/f['path']).is_file())
  with self.assertRaises(Problem):self.studio.approve(t['id'])
  self.assertEqual(self.studio.get('project',self.pid)['artifacts']['scene_images']['value']['files'][0]['path'],self.source['path'])
 def test_invalid_masks_and_source_rejected_before_remote_submit(self):
  invalid=[Image.new('L',(256,256),0),Image.new('L',(256,288),255),Image.new('RGBA',(256,256),(255,255,255,0)),Image.new('RGB',(256,256),(255,0,0))]
  for image in invalid:
   f=self.studio.save_media_bytes(png(image),'image/png')
   with self.assertRaises(Problem):self.submit(maskPath=f['path'])
  for opts in ({'sourcePath':'media/../../foreign.png'},{'sourcePath':self.other},{'seed':'18446744073709551616'}):
   with self.assertRaises(Problem):self.submit(**opts)
  self.assertEqual(self.calls,[]);self.assertEqual(self.uploads,{})
 def test_full_white_reports_absence_of_protection(self):
  mask=self.studio.save_media_bytes(png(Image.new('L',(256,256),255)),'image/png');t=self.wait(self.submit(maskPath=mask['path'])['id']);self.assertEqual(t['status'],'awaiting_approval');proof=t['generation']['runs'][0]['verification'];self.assertEqual(proof['protectedPixels'],0);self.assertFalse(proof['hasProtectedRegion'])
 def test_related_input_change_rejects_stale_approval(self):
  t=self.wait(self.submit()['id']);self.studio.artifact(self.pid,'scenes',{'scenes':[{'id':'s1','name':'new','description':'new'}]});self.assertEqual(self.studio.get('task',t['id'])['status'],'stale')
  with self.assertRaises(Problem):self.studio.approve(t['id'])
 def test_cancel_does_not_interrupt_remote_or_replay(self):
  self.waiting=True;t=self.submit();end=time.monotonic()+5
  while not self.calls and time.monotonic()<end:time.sleep(.01)
  self.studio.cancel(t['id']);time.sleep(.3);self.assertEqual(len(self.calls),1);self.assertEqual(self.studio.get('task',t['id'])['status'],'cancelled');self.assertFalse(any('interrupt' in p for p in self.paths))
 def test_http_failure_does_not_replay(self):
  self.fail_prompt=True;t=self.wait(self.submit()['id']);self.assertEqual(t['status'],'failed');self.assertEqual(len(self.calls),1);self.assertTrue(t['generation']['runs'][0].get('remoteOutcome')=='unknown')
 def test_feather_stays_inside_allowed_region(self):
  t=self.wait(self.submit(feather=8)['id']);self.assertEqual(t['status'],'awaiting_approval',t['error']);run=t['generation']['runs'][0];effective=Image.open(Path(self.tmp.name)/run['grayMask']['path']);self.assertEqual(effective.getpixel((0,0)),0);self.assertEqual(effective.getpixel((78,80)),0);self.assertTrue(any(effective.histogram()[1:255]));self.assertEqual(run['verification']['changedProtectedPixels'],0)

 def test_dynamic_upload_names_do_not_require_placeholder_files(self):
  self.info['LoadImage']['input']['required']['image']=[['existing-file.png']];self.adapter.discover();self.assertTrue(self.adapter.available)
  self.info['UNETLoader']['input']['required']['unet_name']=[['foreign-model.safetensors']]
  with self.assertRaises(Problem):self.adapter.discover()
 def test_remote_error_retains_observed_reason_and_outcome(self):
  self.fail_remote=True;t=self.wait(self.submit()['id']);self.assertEqual(t['status'],'failed');self.assertIn('CUDA OOM fixture',t['error']);self.assertEqual(t['generation']['runs'][0]['remoteOutcome'],'failed');self.assertEqual(len(self.calls),1)

 def test_character_phase_edit_keeps_other_phase(self):
  chars={'characters':[{'id':'c','name':'Cargi','description':'golden corgi','states':[{'id':'pre','name':'孕前','description':'flat belly'},{'id':'preg','name':'孕期','description':'round belly'}]}]};self.studio.artifact(self.pid,'characters',chars);self.studio.artifact(self.pid,'character_images',{'files':[{'assetId':'c','stateId':'pre',**self.source},{'assetId':'c','stateId':'preg',**self.source}]});t=self.wait(self.studio.enqueue(self.pid,'character_images',instruction='rounder belly',item_id='c',options=self.opts(stateId='preg'))['id']);self.assertEqual(t['status'],'awaiting_approval',t['error']);self.studio.approve(t['id']);fs=self.studio.get('project',self.pid)['artifacts']['character_images']['value']['files'];self.assertEqual(len(fs),2);self.assertEqual(next(f['path'] for f in fs if f['stateId']=='pre'),self.source['path']);self.assertNotEqual(next(f['path'] for f in fs if f['stateId']=='preg'),self.source['path'])

if __name__=='__main__':unittest.main(verbosity=2)
