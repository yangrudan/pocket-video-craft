"""Reference uploads and visual consumers through real local HTTP adapters."""
import base64,copy,io,json,tempfile,threading,time,unittest,urllib.request,urllib.error
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer as HTTPServer
from server import Studio,Handler,ThreadingHTTPServer
from artifacts import input_stamp
from references import select,binding
from vllm_adapter import VllmAdapter
from zimage_adapter import ZImageAdapter
from qwen_edit_adapter import QwenEditAdapter
from test_zimage import png
from test_automation import TEXT

class ReferenceTests(unittest.TestCase):
 def setUp(self):
  owner=self;self.calls=[];self.uploads=[];self.graphs=[];self.waiting=False;self.provider_error=False;self.text_block=False;self.entered=threading.Event();self.release=threading.Event();self.gradio_sizes={}
  template=json.loads(Path(__file__).with_name('qwen-masked-api.json').read_text())
  self.info={n['class_type']:{'input':{'required':{k:['STRING'] for k in n['inputs']},'optional':{}}} for n in template.values()};self.info['TextEncodeQwenImage21']['input']['required']['images']=['COMFY_AUTOGROW_V3',{'template':{'input':{'required':{'image':['IMAGE',{}]}},'names':['image_'+str(n) for n in range(1,17)],'min':0}}]
  class Provider(BaseHTTPRequestHandler):
   def log_message(self,*args):pass
   def send(self,value,mime='application/json'):
    raw=json.dumps(value).encode() if mime=='application/json' else value;self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
   def do_GET(self):
    if self.path=='/v1/models':return self.send({'data':[{'id':'qwen27b'}]})
    if self.path=='/object_info':return self.send(owner.info)
    if self.path=='/config':return self.send({'version':'5.14.0','api_prefix':'/gradio_api'})
    if self.path=='/gradio_api/info':return self.send({'named_endpoints':{'/predict':{'parameters':[{'parameter_name':k} for k in ('prompt','height','width','steps','seed')],'returns':[{'component':'Image'}]}}})
    if self.path.startswith('/gradio_api/call/predict/'):
     n=self.path.rsplit('/',1)[1];return self.send(('event: complete\ndata: '+json.dumps([{'path':'/tmp/'+n+'.png','meta':{'_type':'gradio.FileData'}}])+'\n\n').encode(),'text/event-stream')
    if self.path.startswith('/gradio_api/file='):
     n=self.path.rsplit('/',1)[1].split('.')[0];w,h=owner.gradio_sizes[n];return self.send(png(w,h),'image/png')
    if self.path.startswith('/history/'):
     if owner.waiting:return self.send({})
     pid=self.path.rsplit('/',1)[1];return self.send({pid:{'status':{'completed':True,'status_str':'error' if owner.provider_error else 'success','messages':['fixture OOM'] if owner.provider_error else []},'outputs':{'12':{'images':[{'filename':pid+'.png','type':'output'}]}}}})
    if self.path.startswith('/view?'):
     n=int(self.path.split('filename=q-')[1].split('.png')[0]);g=owner.graphs[n-1]
     if '21' in g:return self.send(png(g['21']['inputs']['width'],g['21']['inputs']['height']),'image/png')
     name=g['13']['inputs']['image'];raw=next(raw for upload,raw in owner.uploads if upload==name);return self.send(png(int.from_bytes(raw[16:20],'big'),int.from_bytes(raw[20:24],'big')),'image/png')
    self.send({})
   def do_POST(self):
    raw=self.rfile.read(int(self.headers['Content-Length']))
    if self.path=='/upload/image':
     start=raw.index(b'\x89PNG\r\n\x1a\n');name='uploaded-'+str(len(owner.uploads)+1)+'.png';owner.uploads.append((name,raw[start:]));return self.send({'name':name,'subfolder':'','type':'input'})
    body=json.loads(raw);owner.calls.append((self.path,body))
    if self.path=='/v1/chat/completions':
     stage=body['response_format']['json_schema']['name'].removeprefix('studio_')
     if owner.text_block:owner.entered.set();owner.release.wait(10)
     return self.send({'id':'fixture','choices':[{'finish_reason':'stop','message':{'content':json.dumps(TEXT[stage])}}],'usage':{'prompt_tokens':11,'completion_tokens':12}})
    if self.path=='/gradio_api/call/predict':
     n=str(len(owner.gradio_sizes)+1);owner.gradio_sizes[n]=(body['data'][2],body['data'][1]);return self.send({'event_id':n})
    if self.path=='/prompt':owner.graphs.append(body['prompt']);return self.send({'prompt_id':'q-'+str(len(owner.graphs))})
    self.send({})
  self.provider=HTTPServer(('127.0.0.1',0),Provider);threading.Thread(target=self.provider.serve_forever,daemon=True).start();url='http://127.0.0.1:'+str(self.provider.server_port)
  self.vllm=VllmAdapter(url);self.image=ZImageAdapter(url);self.edit=QwenEditAdapter(url);self.vllm.discover();self.image.discover();self.edit.discover();self.tmp=tempfile.TemporaryDirectory();self.studio=Studio(self.tmp.name,vllm=self.vllm,image=self.image,image_edit=self.edit);self.pid=self.studio.project('实验室参考测试','小狗在房间里')['id']
  self.http=ThreadingHTTPServer(('127.0.0.1',0),Handler);self.http.studio=self.studio;threading.Thread(target=self.http.serve_forever,daemon=True).start();self.url='http://127.0.0.1:'+str(self.http.server_port)
 def tearDown(self):
  self.waiting=False;self.release.set();self.http.shutdown();self.http.server_close();self.studio.pool.shutdown();self.studio.db.close();self.provider.shutdown();self.provider.server_close();self.tmp.cleanup()
 def post(self,path,body):
  with urllib.request.urlopen(urllib.request.Request(self.url+'/api/'+path,json.dumps(body).encode(),{'Content-Type':'application/json'}),timeout=20) as response:return json.load(response)
 def ref(self,name='房间',role='scene',target='房间',enabled=True):
  media=self.post('media',{'mimeType':'image/png','dataBase64':base64.b64encode(png(600,400)).decode()});return {'path':media['path'],'name':name,'role':role,'targetName':target,'description':'保留参考外观','sourceUrl':'https://example.org/photo','enabled':enabled}
 def save(self,rows):
  return self.post(f'projects/{self.pid}/references',{'revision':self.studio.get('project',self.pid)['revision'],'references':rows})
 def rows(self):return [{k:r[k] for k in ('id','path','name','role','targetName','description','sourceUrl','enabled')} for r in self.studio.get('project',self.pid).get('references',[])]
 def wait(self,tid):
  end=time.monotonic()+15
  while time.monotonic()<end:
   t=self.studio.get('task',tid)
   if t['status'] not in ('queued','running'):return t
   time.sleep(.02)
  self.fail('timeout')
 def seed(self):
  for stage in ('direction','script','characters','scenes','storyboard'):self.studio.artifact(self.pid,stage,TEXT[stage])
 def test_upload_revision_provenance_and_safe_legacy_stamps(self):
  p=self.studio.get('project',self.pid);self.assertNotIn('references',input_stamp(p,['script']))
  p=self.save([self.ref()]);r=p['references'][0];self.assertEqual((r['width'],r['height']),(600,400));self.assertEqual(r['sourceUrl'],'https://example.org/photo');self.assertIn('references',input_stamp(p,['script']))
  with self.assertRaises(urllib.error.HTTPError):self.post(f'projects/{self.pid}/references',{'revision':0,'references':[]})
  rows=self.rows();rows[0]['path']=self.ref()['path']
  with self.assertRaises(urllib.error.HTTPError):self.save(rows)
 def test_manual_text_receives_actual_image_content_and_records_evidence(self):
  self.save([self.ref()]);t=self.wait(self.studio.enqueue(self.pid,'direction')['id']);self.assertEqual(t['status'],'awaiting_approval',t['error']);request=next(b for path,b in self.calls if path=='/v1/chat/completions');parts=request['messages'][1]['content'];self.assertIsInstance(parts,list);self.assertTrue(parts[-1]['image_url']['url'].startswith('data:image/jpeg;base64,'));self.assertEqual(t['generation']['references'][0]['path'],self.rows()[0]['path']);self.assertNotIn('base64',json.dumps(t));self.assertEqual(t['generation']['usage']['prompt_tokens'],11)
 def test_reference_images_are_used_as_qwen_inputs_and_keep_originals(self):
  self.seed();p=self.save([self.ref(),self.ref('我','character','小狗')]);originals={r['path']:(Path(self.tmp.name)/r['path']).read_bytes() for r in p['references']}
  t=self.wait(self.studio.enqueue(self.pid,'storyboard_images',item_id='a',options={'width':512,'height':288,'steps':8})['id']);self.assertEqual(t['status'],'awaiting_approval',t['error']);g=self.graphs[0];self.assertIn('images.image_2',g['4']['inputs']);self.assertIn('\"imageIndex\": 1',g['4']['inputs']['prompt']);self.assertIn('\"imageIndex\": 2',g['4']['inputs']['prompt']);self.assertIn('不将两个人的脸混合',g['4']['inputs']['prompt']);self.assertIn('一次曝光',g['4']['inputs']['prompt']);self.assertEqual(g['12']['inputs']['images'],['11',0]);self.assertNotIn('16',g);self.assertEqual(len(t['result']['files'][0]['source']['references']),2);self.assertEqual(t['result']['files'][0]['width'],512);self.assertNotIn('verification',t['result']['files'][0]['source']);self.studio.approve(t['id'])
  for path,raw in originals.items():self.assertEqual((Path(self.tmp.name)/path).read_bytes(),raw)
  self.assertEqual(len(select(self.studio.get('project',self.pid),'scene_images',item_id='room')),1)
 def test_batch_routes_bound_and_unbound_assets_to_qwen(self):
  self.seed();p=self.studio.get('project',self.pid);scenes=copy.deepcopy(TEXT['scenes']);scenes['scenes'].append({'id':'park','name':'公园','description':'空公园'});self.studio.artifact(self.pid,'scenes',scenes);self.save([self.ref()])
  t=self.wait(self.studio.enqueue(self.pid,'scene_images',options={'width':512,'height':288})['id']);self.assertEqual(t['status'],'awaiting_approval',t['error']);files=t['result']['files'];self.assertEqual(len(files),2);self.assertEqual(next(f for f in files if f['assetId']=='room')['source']['provider'],'comfy-qwen-reference');self.assertEqual(next(f for f in files if f['assetId']=='park')['source']['mode'],'text-to-image');self.assertEqual(len(self.graphs),2);self.assertEqual(self.gradio_sizes,{});self.assertNotIn('images.image_1',self.graphs[1]['4']['inputs']);self.assertEqual(self.graphs[1]['10']['inputs']['latent_image'],['21',0])
 def test_unbound_single_asset_uses_qwen_and_portrait_defaults(self):
  self.seed();direction=copy.deepcopy(TEXT['direction']);direction['ratio']='9:16';self.studio.artifact(self.pid,'direction',direction)
  for stage in ('script','characters','scenes','storyboard'):self.studio.artifact(self.pid,stage,TEXT[stage])
  self.save([self.ref()]);self.image.api_name=None
  t=self.wait(self.studio.enqueue(self.pid,'character_images',item_id='c')['id']);self.assertEqual(t['status'],'awaiting_approval',t['error']);self.assertEqual(t['imageBackend'],'qwen-reference');self.assertEqual((t['result']['files'][0]['width'],t['result']['files'][0]['height']),(576,1024));self.assertEqual(t['result']['files'][0]['source']['references'],[]);self.assertEqual(self.gradio_sizes,{})
 def test_qwen_unavailable_rejects_unbound_asset_without_zimage_fallback(self):
  self.seed();self.save([self.ref()]);self.edit.available=False
  with self.assertRaises(urllib.error.HTTPError) as ctx:self.post(f'projects/{self.pid}/tasks',{'stage':'character_images','itemId':'c'})
  self.assertEqual(ctx.exception.code,409);self.assertEqual(self.gradio_sizes,{});self.assertEqual(self.graphs,[])
 def test_masked_edit_uses_approved_source_even_with_unmatched_external_reference(self):
  from PIL import Image
  self.seed();t=self.wait(self.studio.enqueue(self.pid,'scene_images',item_id='room',options={'width':512,'height':288})['id']);self.studio.approve(t['id']);source=t['result']['files'][0]
  self.save([self.ref('未绑定外部环境','scene','不存在的场景')]);self.studio.artifact(self.pid,'scene_images',t['result'])
  data=io.BytesIO();Image.new('L',(512,288),255).save(data,format='PNG');mask=self.studio.save_media_bytes(data.getvalue(),'image/png')
  edited=self.wait(self.post(f'projects/{self.pid}/tasks',{'stage':'scene_images','itemId':'room','instruction':'保持空环境，增加柔和日光','options':{'provider':'qwen-edit','sourcePath':source['path'],'maskPath':mask['path']}})['id']);self.assertEqual(edited['status'],'awaiting_approval',edited['error']);self.assertEqual(edited['generation']['provider'],'qwen-masked-edit')
 def test_new_references_preserve_text_but_invalidate_media(self):
  self.seed();file=self.studio.save_media_bytes(png());self.studio.artifact(self.pid,'scene_images',{'files':[{'assetId':'room',**file}]});p=self.save([self.ref()]);self.assertFalse(p['artifacts']['script']['stale']);self.assertFalse(p['artifacts']['scenes']['stale']);self.assertTrue(p['artifacts']['scene_images']['stale'])
 def test_invalid_and_excess_references_rejected_without_model_call(self):
  rows=[self.ref(str(i),target='') for i in range(5)]
  with self.assertRaises(urllib.error.HTTPError):self.save(rows)
  broken=self.ref();(Path(self.tmp.name)/broken['path']).write_bytes(b'bad')
  with self.assertRaises(urllib.error.HTTPError):self.save([broken])
  self.assertEqual(self.calls,[])
 def test_reference_changes_make_inflight_visual_text_result_stale(self):
  self.save([self.ref()]);self.text_block=True;t=self.studio.enqueue(self.pid,'direction');self.assertTrue(self.entered.wait(5));rows=self.rows();rows[0]['description']='changed';self.save(rows);self.release.set();self.assertEqual(self.wait(t['id'])['status'],'stale')
 def test_automatic_flow_with_reference_and_no_reference_assets(self):
  self.image.api_name=None;self.save([self.ref()]);r=self.post(f'projects/{self.pid}/automation',{'revision':self.studio.get('project',self.pid)['revision'],'mode':'storyboard'})
  end=time.monotonic()+20
  while time.monotonic()<end:
   r=self.studio.get('automation',r['id'])
   if r['status']!='running':break
   time.sleep(.02)
  self.assertEqual(r['status'],'succeeded',r['error']);self.assertGreater(len(self.graphs),0);self.assertEqual(self.gradio_sizes,{});p=self.studio.get('project',self.pid);self.assertEqual(len(p['artifacts']['storyboard_images']['value']['files']),2);self.assertTrue(all(not a['stale'] for a in p['artifacts'].values()))
 def test_reference_save_requires_stopping_an_active_automatic_run(self):
  self.save([self.ref()]);self.text_block=True;r=self.post(f'projects/{self.pid}/automation',{'revision':self.studio.get('project',self.pid)['revision'],'mode':'storyboard'});self.assertTrue(self.entered.wait(5));before=self.studio.get('project',self.pid)
  with self.assertRaises(urllib.error.HTTPError) as ctx:self.save(self.rows())
  self.assertEqual(ctx.exception.code,409);self.assertEqual(self.studio.get('project',self.pid),before);self.post('automations/'+r['id']+'/stop',{});self.release.set();rows=self.rows();rows[0]['description']='new';self.save(rows)
 def test_unmatched_person_reference_stops_before_silent_zimage_fallback(self):
  self.save([self.ref('本人照片','character','我')]);r=self.post(f'projects/{self.pid}/automation',{'revision':self.studio.get('project',self.pid)['revision'],'mode':'storyboard'})
  end=time.monotonic()+10
  while time.monotonic()<end:
   run=self.studio.get('automation',r['id'])
   if run['status']!='running':break
   time.sleep(.02)
  self.assertEqual(run['status'],'failed');self.assertIn('未匹配',run['error']);self.assertEqual(self.gradio_sizes,{});self.assertEqual(self.graphs,[])
  rows=self.rows();rows[0]['targetId']='c';self.save(rows);t=self.wait(self.studio.enqueue(self.pid,'character_images',item_id='c',options={'width':512,'height':512})['id']);self.assertEqual(t['status'],'awaiting_approval',t['error']);self.assertEqual(t['imageBackend'],'qwen-reference');self.assertEqual(t['references'][0]['binding']['targetName'],'小狗')
 def test_explicit_binding_survives_display_name_changes(self):
  self.seed();self.save([self.ref('本人照片','character','我')]);rows=self.rows();rows[0]['targetId']='c';self.save(rows)
  chars=copy.deepcopy(TEXT['characters']);chars['characters'][0]['name']='主角';self.studio.artifact(self.pid,'characters',chars);p=self.studio.get('project',self.pid);selected=select(p,'character_images',item_id='c');self.assertEqual(selected[0]['binding']['targetId'],'c');self.assertEqual(selected[0]['binding']['targetName'],'主角')
 def test_reference_cancel_preserves_remote_identity_without_global_interrupt(self):
  self.seed();self.save([self.ref()]);self.waiting=True;t=self.studio.enqueue(self.pid,'scene_images',item_id='room',options={'width':512,'height':288})
  end=time.monotonic()+5
  while not self.graphs and time.monotonic()<end:time.sleep(.02)
  self.studio.cancel(t['id']);self.waiting=False;self.studio.pool.shutdown();self.assertEqual(self.studio.get('task',t['id'])['status'],'cancelled');self.assertNotIn('scene_images',self.studio.get('project',self.pid)['artifacts']);self.assertEqual(len(self.graphs),1);self.assertFalse(any(path=='/interrupt' for path,_ in self.calls))

if __name__=='__main__':unittest.main(verbosity=2)
