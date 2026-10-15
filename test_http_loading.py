import gzip,json,tempfile,threading,unittest,urllib.request,urllib.error
from unittest.mock import patch
from pathlib import Path
from server import Studio,Handler,ThreadingHTTPServer
import test_zimage as images

class LoadingTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.studio=Studio(self.tmp.name);p=self.studio.project('load','story');self.pid=p['id']
  self.studio.artifact(self.pid,'script',{'episodes':[{'title':'one','text':'test'}]});self.studio.artifact(self.pid,'characters',{'characters':[{'id':'c','name':'C','description':'normal'}]})
  self.raw=images.png();media=self.studio.save_media_bytes(self.raw);self.path=media['path'];file={'assetId':'c',**media,'source':{'parameters':{'seed':42},'graph':{'original':'preserved'}}}
  self.studio.artifact(self.pid,'character_images',{'files':[file]});self.studio.artifact(self.pid,'script',{'episodes':[{'title':'one','text':'test changed'}]})
  self.task={'id':'t','projectId':self.pid,'agentId':'character','agent':self.studio.get('agent','character'),'stage':'character_images','status':'succeeded','projectRevision':3,'instruction':'','shotId':None,'itemId':None,'options':{},'inputStamp':{'original':'retained'},'result':{'files':[file]},'generation':{'model':'fake','usage':{},'runs':[{'graph':{'original':'preserved'}}]}}
  with self.studio.lock:self.studio.put('task','t',self.task)
  self.http=ThreadingHTTPServer(('127.0.0.1',0),Handler);self.http.studio=self.studio;threading.Thread(target=self.http.serve_forever,daemon=True).start();self.url='http://127.0.0.1:'+str(self.http.server_port)
 def tearDown(self):self.http.shutdown();self.http.server_close();self.studio.pool.shutdown();self.studio.db.close();self.tmp.cleanup()
 def get(self,path,headers=None):
  with urllib.request.urlopen(urllib.request.Request(self.url+path,headers=headers or {})) as r:return r.status,dict(r.headers),r.read()
 def test_workspace_summary_preserves_complete_evidence_in_detail_endpoints(self):
  _,_,raw=self.get('/api/state?view=workspace');summary=json.loads(raw);p=summary['projects'][0];t=summary['tasks'][0]
  self.assertNotIn('history',p);self.assertNotIn('inputStamp',t);self.assertNotIn('runs',t['generation']);self.assertTrue(t['hasResult']);self.assertEqual(t['result']['files'][0]['source'],{'parameters':{'seed':42}})
  _,_,raw=self.get('/api/tasks/t');self.assertEqual(json.loads(raw),self.task)
  _,_,raw=self.get('/api/projects/'+self.pid);self.assertEqual(json.loads(raw),self.studio.get('project',self.pid))
  _,_,raw=self.get('/api/state');self.assertIn('history',json.loads(raw)['projects'][0])
 def test_static_assets_served_from_memory_and_etag_revalidated(self):
  with patch.object(Path,'read_bytes',side_effect=AssertionError('unexpected disk read')):status,headers,raw=self.get('/app.js')
  self.assertEqual(status,200);self.assertTrue(raw.startswith(b'const'));self.assertEqual(headers['Cache-Control'],'no-cache')
  with self.assertRaises(urllib.error.HTTPError) as ctx:self.get('/app.js',{'If-None-Match':headers['ETag']})
  self.assertEqual(ctx.exception.code,304);self.assertEqual(ctx.exception.read(),b'')
 def test_gzip_decodes_to_same_fresh_workspace_state(self):
  _,headers,raw=self.get('/api/state?view=workspace',{'Accept-Encoding':'gzip'});self.assertEqual(headers['Content-Encoding'],'gzip');self.assertEqual(headers['Cache-Control'],'no-store');self.assertEqual(json.loads(gzip.decompress(raw)),self.studio.snapshot('workspace'))
 def test_media_range_and_suffix_are_bounded_and_cacheable(self):
  status,headers,raw=self.get('/'+self.path,{'Range':'bytes=0-15'});self.assertEqual(status,206);self.assertEqual(raw,self.raw[:16]);self.assertEqual(headers['Content-Range'],f'bytes 0-15/{len(self.raw)}');self.assertIn('immutable',headers['Cache-Control'])
  _,_,raw=self.get('/'+self.path,{'Range':'bytes=-20'});self.assertEqual(raw,self.raw[-20:])
  _,_,raw=self.get('/'+self.path);self.assertEqual(raw,self.raw)
 def test_invalid_range_and_unknown_workspace_view_rejected(self):
  for value in ('bytes=999999-','bytes=1-0','bytes=1-2,4-5','bytes=-0'):
   with self.assertRaises(urllib.error.HTTPError) as ctx:self.get('/'+self.path,{'Range':value})
   self.assertEqual(ctx.exception.code,416)
  with self.assertRaises(urllib.error.HTTPError) as ctx:self.get('/api/state?view=unknown')
  self.assertEqual(ctx.exception.code,400)

if __name__=='__main__':unittest.main(verbosity=2)
