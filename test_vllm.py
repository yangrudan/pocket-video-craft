import json, os, tempfile, threading, unittest, subprocess, socket, sys, time, urllib.request
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from artifacts import json_schema
from errors import Problem
from server import Studio
from vllm_adapter import VllmAdapter

class VllmTests(unittest.TestCase):
 def setUp(self):
  self.discovery_failure=False;self.requests=[];self.reply={'id':'generation-id','choices':[{'finish_reason':'stop','message':{'content':json.dumps({'style':'写实','ratio':'16:9','notes':'夜间'})}}],'usage':{'prompt_tokens':120,'completion_tokens':30,'total_tokens':150}}
  owner=self
  class Handler(BaseHTTPRequestHandler):
   def log_message(self,*args):pass
   def do_GET(self):
    if owner.discovery_failure:
     self.send_response(503);self.end_headers();self.wfile.write(b'{"error":{"message":"fixture model offline"}}');return
    self.send({'data':[{'id':'qwen27b'}]})
   def do_POST(self):
    owner.requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))));self.send(owner.reply)
   def send(self,value):
    self.send_response(200);self.end_headers();self.wfile.write(json.dumps(value).encode())
  self.http=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=self.http.serve_forever,daemon=True).start()
  self.adapter=VllmAdapter(f'http://127.0.0.1:{self.http.server_port}');self.adapter.discover()
  self.tmp=tempfile.TemporaryDirectory();self.studio=Studio(self.tmp.name,vllm=self.adapter)
  self.project=self.studio.project('test','创意');self.project['history']=[{'text':'never-send-history'}]
  self.task={'stage':'direction','agentId':'director','agent':self.studio.get('agent','director'),'instruction':'竖屏可选'}
 def tearDown(self):
  self.studio.pool.shutdown();self.studio.db.close();self.tmp.cleanup();self.http.shutdown();self.http.server_close()
 def test_discovery_and_bounded_owned_context(self):
  with patch.dict(os.environ,{'STUDIO_VLLM_KEY':'not-persisted-test-key'}):
   value,meta=self.adapter.generate(self.task,self.project)
  self.assertEqual(value['ratio'],'16:9');self.assertEqual(meta['usage']['total_tokens'],150)
  request=self.requests[0];self.assertEqual(request['model'],'qwen27b');self.assertFalse(request['chat_template_kwargs']['enable_thinking'])
  self.assertNotIn('never-send-history',json.dumps(request));self.assertNotIn('not-persisted-test-key',json.dumps(meta));self.assertEqual(request['response_format']['type'],'json_schema')
 def test_missing_model_fails_before_inference(self):
  self.task['agent']['model']='wrong-model'
  with self.assertRaises(Problem) as cm:self.adapter.generate(self.task,self.project)
  self.assertEqual(cm.exception.code,'provider_model_missing');self.assertEqual(self.requests,[])
 def test_truncation_is_not_repaired(self):
  self.reply['choices'][0]['finish_reason']='length'
  with self.assertRaises(Problem) as cm:self.adapter.generate(self.task,self.project)
  self.assertEqual(cm.exception.code,'incomplete_generation')
 def test_malformed_and_invalid_artifact(self):
  self.reply['choices'][0]['message']['content']='```json\n{}\n```'
  with self.assertRaises(Problem) as cm:self.adapter.generate(self.task,self.project)
  self.assertEqual(cm.exception.code,'invalid_artifact_json')
  self.reply['choices'][0]['message']['content']='{"ratio":"invalid","style":"s"}'
  with self.assertRaises(Problem):self.adapter.generate(self.task,self.project)
 def test_text_model_cannot_generate_media(self):
  self.task['stage']='video'
  with self.assertRaises(Problem) as cm:self.adapter.generate(self.task,self.project)
  self.assertEqual(cm.exception.code,'unsupported_stage');self.assertEqual(self.requests,[])
 def test_empty_asset_references_in_schema(self):
  self.project['artifacts']={'script':{'value':{'episodes':[{'title':'one','text':'story'}]}},'characters':{'value':{'characters':[]}},'scenes':{'value':{'scenes':[]}}}
  shot=json_schema('storyboard',self.project)['properties']['shots']['items']['properties']
  self.assertEqual(shot['characterIds']['maxItems'],0);self.assertEqual(shot['sceneId']['enum'],[''])
 def test_cli_keeps_workspace_available_when_text_service_is_offline(self):
  self.discovery_failure=True
  with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
  env={k:v for k,v in os.environ.items() if not k.startswith('STUDIO_')}
  with tempfile.TemporaryFile() as log:
   process=subprocess.Popen([sys.executable,str(Path(__file__).with_name('server.py')),'--port',str(port),'--data-dir',str(Path(self.tmp.name)/'offline-cli'),'--vllm-url',self.adapter.base_url,'--image-url','','--edit-url','','--comfy-url',''],env=env,stdout=log,stderr=log)
   try:
    url='http://127.0.0.1:'+str(port)+'/api/'
    for _ in range(100):
     try:
      with urllib.request.urlopen(url+'state?view=workspace',timeout=1) as response:state=json.load(response)
      break
     except OSError:
      self.assertIsNone(process.poll());time.sleep(.05)
    else:self.fail('offline CLI did not start')
    self.assertFalse(state['textProvider']['available']);self.assertIn('fixture model offline',state['textProvider']['unavailableReason'])
    with urllib.request.urlopen(urllib.request.Request(url+'projects',json.dumps({'title':'offline','brief':'story'}).encode(),{'Content-Type':'application/json'})) as response:project=json.load(response)
    with urllib.request.urlopen(url+'state?view=workspace') as response:state=json.load(response)
    self.assertEqual(state['projects'][0]['id'],project['id']);self.assertFalse(state['projects'][0]['stageReadiness']['direction']['ready'])
   finally:
    process.terminate()
    try:process.wait(timeout=5)
    except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
 def test_invalid_endpoint_identity(self):
  for url in ('file:///tmp','http://user:password@localhost:8000','http://localhost:8000?x=1'):
   with self.assertRaises(Problem):VllmAdapter(url)
if __name__=='__main__':unittest.main(verbosity=2)
