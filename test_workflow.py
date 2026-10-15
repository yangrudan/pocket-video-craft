import base64, importlib.util, json, os, subprocess, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from server import Studio, Problem

class WorkflowTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.studio=Studio(self.tmp.name);self.p=self.studio.project('测试短剧','跨集复用同一角色');self.pid=self.p['id']
 def tearDown(self):
  self.studio.pool.shutdown(wait=True);self.studio.db.close();self.tmp.cleanup()
 def artifact(self,stage,value):return self.studio.artifact(self.pid,stage,value)
 def seed(self):
  self.artifact('script',{'episodes':[{'title':'第1集','text':'小林在车站等候。'}]})
  self.artifact('characters',{'characters':[{'id':'lin','name':'小林','description':'红色外套'}]})
  self.artifact('scenes',{'scenes':[{'id':'station','name':'车站','description':'夜晚'}]})
  self.artifact('storyboard',{'shots':[{'id':'shot1','episode':1,'description':'小林等候','duration':0.5,'characterIds':['lin'],'sceneId':'station','dialogue':''}]})
 def wait(self,tid):
  end=time.monotonic()+15
  while time.monotonic()<end:
   t=self.studio.get('task',tid)
   if t['status'] not in ('queued','running'):return t
   time.sleep(.03)
  self.fail('task did not complete')
 def test_dependency_and_identity(self):
  with self.assertRaises(Problem):self.artifact('storyboard',{'shots':[]})
  self.seed();v=self.studio.get('project',self.pid)['artifacts']['storyboard']['value'];v['shots'][0]['characterIds']=['unknown']
  with self.assertRaises(Problem):self.artifact('storyboard',v)
  self.assertEqual(self.studio.get('project',self.pid)['revision'],4)
 def test_edit_invalidates_transitive_outputs_and_preserves_history(self):
  self.seed();p=self.artifact('script',{'episodes':[{'title':'第1集','text':'新故事'}]})
  self.assertTrue(all(p['artifacts'][k]['stale'] for k in ['characters','scenes','storyboard']))
  self.assertEqual(p['history'][0]['value']['episodes'][0]['text'],'小林在车站等候。')
  with self.assertRaises(Problem):self.studio.enqueue(self.pid,'video')
 def test_unconfigured_and_disabled_provider_fail_honestly(self):
  with patch.dict(os.environ,{},clear=True):
   with self.assertRaises(Problem) as cm:self.studio.enqueue(self.pid,'script')
   self.assertEqual(cm.exception.code,'provider_unconfigured')
  self.studio.agent('writer',{'enabled':False})
  with self.assertRaises(Problem) as cm:self.studio.enqueue(self.pid,'script')
  self.assertEqual(cm.exception.code,'agent_disabled')
 def test_revision_conflict_and_persistence(self):
  self.seed()
  with self.assertRaises(Problem):self.studio.artifact(self.pid,'script',{'episodes':[{'title':'一','text':'二'}]},expected=0)
  self.studio.agent('writer',{'model':'my-model','skills':['拆集']})
  reopened=Studio(self.tmp.name)
  self.assertEqual(reopened.get('project',self.pid)['revision'],4);self.assertEqual(reopened.get('agent','writer')['skills'],['拆集']);reopened.pool.shutdown();reopened.db.close()
 def test_media_validation(self):
  with self.assertRaises(Problem):self.studio.save_media('video/mp4',base64.b64encode(b'not media').decode())
  with self.assertRaises(Problem):self.studio.save_media('image/png','invalid base64')
 def test_real_ffmpeg_assembly(self):
  self.seed();fixture=Path(self.tmp.name)/'fixture.mp4'
  subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-f','lavfi','-i','color=c=blue:s=64x64:d=0.5','-c:v','libx264','-pix_fmt','yuv420p',str(fixture)],check=True,timeout=20)
  media=self.studio.save_media('video/mp4',base64.b64encode(fixture.read_bytes()).decode());self.artifact('video',{'files':[{'shotId':'shot1',**media}]})
  t=self.studio.enqueue(self.pid,'assemble');t=self.wait(t['id']);self.assertEqual(t['status'],'succeeded',t['error'])
  result=Path(self.tmp.name)/t['result']['path'];self.assertTrue(result.is_file())
  probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(result)]))
  self.assertAlmostEqual(float(probe['format']['duration']),.5,delta=.1);self.assertEqual(probe['streams'][0]['width'],1280)
 def test_real_ffmpeg_preserves_audio_and_fills_silent_clip(self):
  self.seed();board=self.studio.get('project',self.pid)['artifacts']['storyboard']['value'];board['shots'].append({**board['shots'][0],'id':'shot2'});self.artifact('storyboard',board)
  files=[]
  for i,tone in enumerate((True,False)):
   path=Path(self.tmp.name)/f'audio-fixture-{i}.mp4';args=['ffmpeg','-nostdin','-v','error','-y','-f','lavfi','-i','color=c=blue:s=64x64:d=0.5']
   if tone:args+=['-f','lavfi','-i','sine=frequency=440:duration=0.5','-c:a','aac','-shortest']
   args+=['-c:v','libx264','-pix_fmt','yuv420p',str(path)];subprocess.run(args,check=True,timeout=20)
   files.append({'shotId':'shot'+str(i+1),**self.studio.save_media_bytes(path.read_bytes(),'video/mp4')})
  self.artifact('video',{'files':files});t=self.wait(self.studio.enqueue(self.pid,'assemble',options={'keepAudio':True})['id']);self.assertEqual(t['status'],'succeeded',t['error']);self.assertTrue(t['result']['audioPreserved'])
  path=Path(self.tmp.name)/t['result']['path'];probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)]));audio=next(s for s in probe['streams'] if s['codec_type']=='audio');self.assertEqual(audio['sample_rate'],'48000');self.assertAlmostEqual(float(probe['format']['duration']),1,delta=.15)
  import array
  pcm=array.array('h',subprocess.check_output(['ffmpeg','-v','error','-i',str(path),'-f','s16le','-ac','1','-ar','48000','pipe:1'],timeout=20));self.assertGreater(sum(abs(x) for x in pcm[:9600])/9600,100);self.assertLess(sum(abs(x) for x in pcm[-9600:])/9600,10)
 def test_gateway_approval_stale_and_cancel(self):
  entered=threading.Event();release=threading.Event();seen=[]
  class Gateway(BaseHTTPRequestHandler):
   def log_message(self,*args):pass
   def do_POST(self):
    seen.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))));entered.set();release.wait(5)
    data=json.dumps({'artifact':{'episodes':[{'title':'网关剧本','text':'实际协议测试产物'}]}}).encode();self.send_response(200);self.end_headers();self.wfile.write(data)
  server=ThreadingHTTPServer(('127.0.0.1',0),Gateway);threading.Thread(target=server.serve_forever,daemon=True).start()
  try:
   with patch.dict(os.environ,{'STUDIO_GATEWAY_URL':f'http://127.0.0.1:{server.server_port}'},clear=True):
    t=self.studio.enqueue(self.pid,'script','写一集');self.assertTrue(entered.wait(5));self.artifact('script',{'episodes':[{'title':'手动稿','text':'较新稿件'}]});release.set();self.assertEqual(self.wait(t['id'])['status'],'stale')
    self.assertEqual(self.studio.get('project',self.pid)['artifacts']['script']['value']['episodes'][0]['text'],'较新稿件')
    t=self.studio.enqueue(self.pid,'script');t=self.wait(t['id']);self.assertEqual(t['status'],'awaiting_approval');self.studio.approve(t['id']);self.assertEqual(self.studio.get('task',t['id'])['status'],'succeeded')
    entered.clear();release.clear();t=self.studio.enqueue(self.pid,'script');self.assertTrue(entered.wait(5));self.studio.cancel(t['id']);release.set();self.assertEqual(self.wait(t['id'])['status'],'cancelled')
    self.assertEqual(seen[0]['agent']['id'],'writer');self.assertNotIn('history',seen[0]['project'])
  finally:release.set();server.shutdown();server.server_close()
 def test_restart_does_not_replay_generation(self):
  with self.studio.lock:self.studio.put('task','t',{'id':'t','status':'running'})
  reopened=Studio(self.tmp.name);self.assertEqual(reopened.get('task','t')['status'],'failed');reopened.pool.shutdown();reopened.db.close()

if __name__=='__main__':unittest.main(verbosity=2)
