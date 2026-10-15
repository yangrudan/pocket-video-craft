import io,json,struct,tempfile,threading,time,unittest,zlib
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from errors import Problem
from media import inspect_media
from server import Studio
from zimage_adapter import ZImageAdapter,sse_events

def png(width=256,height=256):
 def chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
 return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,2,0,0,0))+chunk(b'IDAT',zlib.compress((b'\x00'+b'\x20\x40\x60'*width)*height))+chunk(b'IEND',b'')

class ImagesTests(unittest.TestCase):
 def setUp(self):
  owner=self;self.calls=[];self.fail_at=None;self.bad_url=False
  class Handler(BaseHTTPRequestHandler):
   def log_message(self,*args):pass
   def do_POST(self):
    owner.calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))));self.reply({'event_id':str(len(owner.calls))})
   def do_GET(self):
    if self.path=='/config':return self.reply({'version':'5.14.0','api_prefix':'/gradio_api'})
    if self.path=='/gradio_api/info':return self.reply({'named_endpoints':{'/predict':{'parameters':[{'parameter_name':k} for k in ['prompt','height','width','steps','seed']],'returns':[{'component':'Image'}]}}})
    if self.path.startswith('/gradio_api/call/predict/'):
     id=int(self.path.rsplit('/',1)[1]);event='error' if id==owner.fail_at else 'complete';data=None if event=='error' else [{'path':'/tmp/server/image.png','meta':{'_type':'gradio.FileData'},'url':f'http://127.0.0.1:{self.server.server_port}/gradio_api/file=/tmp/server/image.png'}]
     if owner.bad_url:data[0]['url']='http://example.invalid/private'
     raw=('event: heartbeat\ndata: null\n\nevent: '+event+'\ndata: '+json.dumps(data)+'\n\n').encode();return self.reply_bytes(raw,'text/event-stream')
    return self.reply_bytes(png(width=owner.calls[-1]['data'][2],height=owner.calls[-1]['data'][1]),'image/png')
   def reply(self,value):self.reply_bytes(json.dumps(value).encode(),'application/json')
   def reply_bytes(self,value,mime):self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(value)));self.end_headers();self.wfile.write(value)
  self.http=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=self.http.serve_forever,daemon=True).start();self.adapter=ZImageAdapter(f'http://127.0.0.1:{self.http.server_port}');self.adapter.discover();self.tmp=tempfile.TemporaryDirectory();self.s=Studio(self.tmp.name,image=self.adapter)
  p=self.s.project('图片测试','场景图');self.pid=p['id'];self.s.artifact(self.pid,'script',{'episodes':[{'title':'一','text':'两个场景'}]});self.s.artifact(self.pid,'scenes',{'scenes':[{'id':'s1','name':'车站','description':'夜晚'},{'id':'s2','name':'房间','description':'白天'}]})
 def tearDown(self):self.s.pool.shutdown();self.s.db.close();self.tmp.cleanup();self.http.shutdown();self.http.server_close()
 def wait(self,tid):
  end=time.monotonic()+5
  while time.monotonic()<end:
   t=self.s.get('task',tid)
   if t['status'] not in ('queued','running'):return t
   time.sleep(.02)
  self.fail('task timeout')
 def run_images(self,item=None):
  t=self.s.enqueue(self.pid,'scene_images',options={'width':256,'height':256,'steps':9,'seed':42},item_id=item);return self.wait(t['id'])
 def test_production_task_and_media_provenance(self):
  t=self.run_images();self.assertEqual(t['status'],'awaiting_approval',t['error']);self.assertEqual(len(t['result']['files']),2);self.s.approve(t['id'])
  p=self.s.get('project',self.pid);files=p['artifacts']['scene_images']['value']['files'];self.assertEqual([f['assetId'] for f in files],['s1','s2'])
  self.assertEqual(self.calls[0]['data'][1:],[256,256,9,42]);self.assertEqual(self.calls[1]['data'][-1],43)
  self.assertEqual(files[0]['source']['sourcePath'],'/tmp/server/image.png');self.assertEqual(len(files[0]['sha256']),64);self.assertTrue((Path(self.tmp.name)/files[0]['path']).exists())
 def test_partial_failure_retains_completed_assets(self):
  self.fail_at=2;t=self.run_images();self.assertEqual(t['status'],'failed');self.assertEqual(len(t['result']['files']),1);self.assertNotIn('scene_images',self.s.get('project',self.pid)['artifacts'])
 def test_foreign_advertised_url_is_retained_but_not_fetched(self):
  self.bad_url=True;t=self.run_images('s1');self.assertEqual(t['status'],'awaiting_approval');source=t['result']['files'][0]['source'];self.assertFalse(source['advertisedOriginMatches']);self.assertEqual(source['sourceUrl'],'http://example.invalid/private');self.assertTrue(source['downloadUrl'].startswith(self.adapter.base_url))
 def test_local_selection_keeps_other_assets(self):
  t=self.run_images();self.s.approve(t['id']);old=self.s.get('project',self.pid)['artifacts']['scene_images']['value']['files'][1]['path'];t=self.run_images('s1');self.s.approve(t['id']);files=self.s.get('project',self.pid)['artifacts']['scene_images']['value']['files'];self.assertEqual(next(f['path'] for f in files if f['assetId']=='s2'),old)
 def test_invalid_options_before_remote_submission(self):
  for opts in ({'width':255},{'steps':0},{'seed':-1},{'width':2048,'height':2048},{'referenceImage':'unsupported'}):
   with self.assertRaises(Problem):self.s.enqueue(self.pid,'scene_images',options=opts)
  self.assertEqual(self.calls,[])
 def test_stale_input_preserves_media_but_not_application(self):
  t=self.run_images('s1');self.s.artifact(self.pid,'scenes',{'scenes':[{'id':'s1','name':'新场景','description':'更新'}]});self.assertEqual(self.s.get('task',t['id'])['status'],'stale')
  with self.assertRaises(Problem):self.s.approve(t['id'])
 def test_scene_prompt_explicitly_excludes_people_and_animals(self):
  p=self.s.get('project',self.pid);task={'stage':'scene_images','itemId':'s1','shotId':None,'options':self.adapter.options({},p,'scene_images'),'instruction':''};prompt=self.adapter.plan(task,p)[0]['prompt'];self.assertIn('纯环境',prompt);self.assertIn('不出现任何人物、动物',prompt)
 def test_selected_prompt_replacement_uses_explicit_description(self):
  t=self.s.enqueue(self.pid,'scene_images',instruction='空白墙壁与一把椅子',options={'width':256,'height':256,'promptMode':'replace'},item_id='s1');t=self.wait(t['id']);self.assertEqual(t['status'],'awaiting_approval',t['error'])
  self.assertIn('空白墙壁与一把椅子',self.calls[0]['data'][0]);self.assertNotIn('夜晚',self.calls[0]['data'][0]);self.assertEqual(t['options']['promptMode'],'replace')
  self.s.cancel(t['id'])
  with self.assertRaises(Problem):self.s.enqueue(self.pid,'scene_images',instruction='空白墙壁',options={'promptMode':'replace'})

 def test_stream_parser_and_format(self):
  self.assertEqual(list(sse_events(io.BytesIO(b'event: complete\ndata: [\ndata: ]\n\n'))),[('complete','[\n]')])
  with self.assertRaises(Problem):list(sse_events(io.BytesIO(b'data: '+b'a'*65536+b'\n\n')))
  self.assertEqual(inspect_media(png())['width'],256)
  with self.assertRaises(Problem):inspect_media(png(),'image/webp')

if __name__=='__main__':unittest.main(verbosity=2)
