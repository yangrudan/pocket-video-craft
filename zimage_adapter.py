"""Gradio call/SSE/FileData owner for the user's fixed Z-Image-Turbo service."""
import http.client, json, socket, threading, time, urllib.error, urllib.request
from urllib.parse import quote, urljoin, urlsplit
from errors import Problem, check
from artifacts import IMAGE_STAGES
from image_tasks import image_options,plan_images


def sse_events(response):
 event='message';data=[];size=0
 while True:
  raw=response.readline(65537)
  if not raw:break
  check(len(raw)<=65536,'图片事件行超过64KiB预算','response_capacity')
  size+=len(raw);check(size<=1024*1024,'图片事件流超过1MiB预算','response_capacity')
  try:line=raw.decode('utf-8').rstrip('\r\n')
  except UnicodeError:raise Problem('invalid_provider_stream','图片事件流编码无效') from None
  if not line:
   if data:yield event,'\n'.join(data)
   event='message';data=[]
  elif line.startswith('event:'):event=line[6:].lstrip(' ')
  elif line.startswith('data:'):data.append(line[5:].lstrip(' '))
 if data:yield event,'\n'.join(data)

class ZImageAdapter:
 stages=frozenset(IMAGE_STAGES)
 def __init__(self,url):
  p=urlsplit(url);check(p.scheme in ('http','https') and p.hostname and not p.username and not p.password and not p.query and not p.fragment,'图片服务URL无效')
  self.base_url=url.rstrip('/');self.origin=(p.scheme,p.netloc);self.api_prefix=None;self.api_name=None;self.version=None;self.unavailable_reason=None;self.lock=threading.Lock()
 def open(self,url,payload=None,timeout=30):
  check((urlsplit(url).scheme,urlsplit(url).netloc)==self.origin,'图片请求离开选定服务','provider_origin_mismatch')
  request=urllib.request.Request(url,None if payload is None else json.dumps(payload,ensure_ascii=False).encode(),{'Content-Type':'application/json'})
  try:
   origin=self.origin
   class ScopedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
     check((urlsplit(newurl).scheme,urlsplit(newurl).netloc)==origin,'图片服务重定向到其他来源','provider_origin_mismatch')
     return super().redirect_request(req,fp,code,msg,headers,newurl)
   response=urllib.request.build_opener(ScopedRedirect()).open(request,timeout=timeout)
   check((urlsplit(response.geturl()).scheme,urlsplit(response.geturl()).netloc)==self.origin,'图片服务重定向到其他来源','provider_origin_mismatch')
   return response
  except urllib.error.HTTPError as e:raise Problem('image_http_error',f'图片服务返回HTTP {e.code}',502) from None
  except (TimeoutError,socket.timeout):raise Problem('image_timeout','图片服务等待超时；不会重放生成请求。',504) from None
  except urllib.error.URLError:raise Problem('image_unreachable','无法连接图片服务',502) from None
 def read_json(self,url,payload=None):
  with self.open(url,payload) as response:data=response.read(1024*1024+1)
  check(len(data)<=1024*1024,'图片服务JSON超过1MiB预算','response_capacity')
  try:return json.loads(data)
  except ValueError:raise Problem('invalid_provider_json','图片服务JSON格式错误') from None
 def discover(self):
  config=self.read_json(self.base_url+'/config');check(isinstance(config,dict),'Gradio配置无效')
  prefix=config.get('api_prefix');check(isinstance(prefix,str) and prefix.startswith('/') and '..' not in prefix and '?' not in prefix,'Gradio API前缀无效')
  info=self.read_json(self.base_url+prefix+'/info');endpoints=info.get('named_endpoints',{}) if isinstance(info,dict) else {}
  candidates=[name for name,endpoint in endpoints.items() if isinstance(endpoint,dict) and [p.get('parameter_name') for p in endpoint.get('parameters',[]) if isinstance(p,dict)]==['prompt','height','width','steps','seed'] and len(endpoint.get('returns',[]))==1 and endpoint['returns'][0].get('component')=='Image']
  check(len(candidates)==1,'未找到唯一匹配脚本参数的图片API','image_contract_mismatch')
  self.api_prefix=prefix;self.api_name=candidates[0].lstrip('/');self.version=config.get('version')
 def public_config(self):return {'type':'gradio-zimage','baseUrl':self.base_url,'model':'Z-Image-Turbo','apiName':self.api_name,'version':self.version,'stages':sorted(self.stages),'referenceImagesSupported':False,'available':self.api_name is not None,'unavailableReason':self.unavailable_reason}
 def options(self,value,project,stage):return image_options(value,project,stage)
 def plan(self,task,project):
  check(self.api_name is not None,'图片服务尚未成功发现API，请检查服务连接','provider_unavailable',503)
  return plan_images(task,project)
 def generate(self,task,project,save_media,cancelled,progress):
  plan=self.plan(task,project);files=[];runs=[];start=time.monotonic()
  meta={'provider':'gradio-zimage','baseUrl':self.base_url,'model':'Z-Image-Turbo','usage':{},'runs':runs,'elapsedSeconds':0,'finishReason':'running'}
  def report():
   meta['elapsedSeconds']=round(time.monotonic()-start,3);progress({'files':files},meta)
  for job in plan:
   while not self.lock.acquire(timeout=.25):check(not cancelled(),'本地任务已取消','cancelled')
   try:
    check(not cancelled(),'本地任务已取消','cancelled');params=job['parameters'];started=time.monotonic()
    submission=self.read_json(self.base_url+self.api_prefix+'/call/'+quote(self.api_name,safe=''),{'data':[job['prompt'],params['height'],params['width'],params['steps'],params['seed']]})
    event_id=submission.get('event_id');check(isinstance(event_id,str) and event_id.isalnum(),'图片服务未返回有效event_id','invalid_provider_response')
    run={'itemId':job['id'],**{k:job[k] for k in ('stateId','stateName') if k in job},'eventId':event_id,'prompt':job['prompt'],'parameters':params,'status':'submitted'};runs.append(run);report()
    output=None;deadline=time.monotonic()+300
    try:
     response=self.open(self.base_url+self.api_prefix+'/call/'+quote(self.api_name,safe='')+'/'+event_id,timeout=30)
     with response:
      for event,data in sse_events(response):
       check(not cancelled(),'本地任务已取消；远端生成可能继续','cancelled');check(time.monotonic()<deadline,'图片任务超过300秒等待预算','image_timeout')
       if event=='complete':
        try:output=json.loads(data)
        except ValueError:raise Problem('invalid_provider_response','图片完成事件不是JSON') from None
        break
       if event=='error':raise Problem('image_generation_failed','图片服务报告生成失败；已完成素材保留。',502)
    except (http.client.IncompleteRead, ConnectionError, OSError):raise Problem('image_stream_interrupted','图片事件流中断；任务已提交，不会自动重放。请检查图片服务器日志。',502) from None
    check(isinstance(output,list) and len(output)==1 and isinstance(output[0],dict),'图片响应未包含唯一文件','invalid_provider_response');file=output[0]
    run.update(status='remote_completed',returnedFile=dict(file));report()
    path=file.get('path');url=file.get('url');check(isinstance(path,str) and path,'图片返回缺少来源文件路径','invalid_provider_response')
    if not isinstance(url,str) or not url:url=self.base_url+self.api_prefix+'/file='+quote(path,safe='/')
    advertised_url=urljoin(self.base_url+'/',url);p=urlsplit(advertised_url)
    run.update(sourcePath=path,sourceUrl=advertised_url,advertisedOriginMatches=(p.scheme,p.netloc)==self.origin)
    check(isinstance(file.get('meta'),dict) and file['meta'].get('_type')=='gradio.FileData','图片返回不是Gradio FileData','invalid_provider_response')
    url=self.base_url+self.api_prefix+'/file='+quote(path,safe='/');run['downloadUrl']=url;report()
    with self.open(url) as response:raw=response.read(16*1024*1024+1)
    check(not cancelled(),'本地任务已取消','cancelled');local=save_media(raw,None,(params['width'],params['height']));run.update(status='completed',elapsedSeconds=round(time.monotonic()-started,3),sourcePath=path,sourceUrl=advertised_url,downloadUrl=url,sha256=local['sha256'])
    files.append({job['identity']:job['id'],**{k:job[k] for k in ('stateId','stateName') if k in job},**local,'source':dict(run),'prompt':job['prompt']});report()
   finally:self.lock.release()
  selected=task.get('itemId') or task.get('shotId')
  if selected:
   identity=IMAGE_STAGES[task['stage']][2];artifact=project['artifacts'].get(task['stage'],{});existing=[] if artifact.get('stale') else artifact.get('value',{}).get('files',[])
   state_id=task['options'].get('stateId');files=[r for r in existing if not (r.get(identity)==selected and (not state_id or r.get('stateId')==state_id))]+files
  meta.update(finishReason='complete',elapsedSeconds=round(time.monotonic()-start,3));return {'files':files},meta
