"""Gradio call/SSE/FileData owner for the user's fixed Z-Image-Turbo service."""
import http.client, json, socket, threading, time, urllib.error, urllib.request
from urllib.parse import quote, urljoin, urlsplit
from errors import Problem, check
from artifacts import character_profiles, character_appearance

IMAGE_STAGES={'character_images':('characters','characters','assetId'),'scene_images':('scenes','scenes','assetId'),'storyboard_images':('storyboard','shots','shotId')}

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
 def options(self,value,project,stage):
  check(isinstance(value,dict),'图片参数必须是对象')
  check(set(value)<= ({'width','height','steps','seed','stateId','promptMode'} if stage=='character_images' else {'width','height','steps','seed','promptMode'}),'未知图片参数')
  check(value.get('promptMode','append') in ('append','replace'),'图片提示词模式无效')
  check('stateId' not in value or isinstance(value['stateId'],str) and value['stateId'],'角色阶段选择无效')
  ratio=project['artifacts'].get('direction',{}).get('value',{}).get('ratio','16:9')
  default=(1024,1024) if stage=='character_images' else ((576,1024) if ratio=='9:16' else (1024,576))
  result={'width':default[0],'height':default[1],'steps':9,'seed':42,**value}
  for k in ('width','height'):check(type(result[k]) is int and 256<=result[k]<=2048 and result[k]%32==0,'图片尺寸需为256至2048之间的32倍数（本地资源配置）')
  check(result['width']*result['height']<=2097152,'单图超过2M像素生成预算');check(type(result['steps']) is int and 1<=result['steps']<=50,'步数需为1至50');check(type(result['seed']) is int and 0<=result['seed']<=2**32-1,'种子需为0至2^32-1整数')
  return result
 def plan(self,task,project):
  check(self.api_name is not None,'图片服务尚未成功发现API，请检查服务连接','provider_unavailable',503)
  stage=task['stage'];source,key,identity=IMAGE_STAGES[stage];rows=project['artifacts'][source]['value'][key]
  chosen=task.get('itemId') or task.get('shotId')
  if task['options'].get('promptMode')=='replace':check(chosen and task['instruction'].strip(),'替换提示词需选择单张图片并输入完整画面描述')
  if chosen:rows=[r for r in rows if r['id']==chosen];check(len(rows)==1,'所选图片资产不存在')
  if stage=='character_images':
   expanded=[]
   for r in rows:
    if r.get('states'):
     for state in r['states']:expanded.append({**r,'stateId':state['id'],'stateName':state['name'],'description':character_appearance(r,state['id'])['description']})
    else:expanded.append(r)
   rows=expanded
   if task['options'].get('stateId'):
    check(chosen is not None,'单阶段生成需指定角色');rows=[r for r in rows if r.get('stateId')==task['options']['stateId']];check(len(rows)==1,'所选角色阶段不存在')
  check(0<len(rows)<=20,'单任务需生成1至20张图片；更多资产请逐项生成','image_capacity')
  style=project['artifacts'].get('direction',{}).get('value',{}).get('style','写实')
  result=[]
  for i,row in enumerate(rows):
   if stage=='character_images':
    count=row.get('subjectCount',1);subjects='一个独立角色的全身参考图，远一点的完整全身构图，从头顶到所有脚尖全部在画面内，上下留白，不裁切身体，仅该角色，不带其他人物或动物。' if count==1 else f'群体角色参考图，恰好{count}个主体，各主体完整可见，排列清楚，无其他角色。'
    if count==9:subjects+='三行三列排列，每行恰好三只，共九只独立完整身体，无重复头部，无重叠，无文字。'
    prompt=f"角色设定图，{subjects}简洁背景。角色：{row['name']}。{row['description']}。"
   elif stage=='scene_images':prompt=f"纯环境场景设定图，空场景，展现建筑、家具、环境、光照和构图。场景：{row['name']}。{row['description']}。只画环境，不出现任何人物、动物、宠物、角色、剪影或人形背景。"
   else:
    scenes={r['id']:r for r in project['artifacts']['scenes']['value']['scenes']}
    profiles='\n'.join(f"独立角色【{c['name']}】的专属外观（只适用于该角色）：{c['description']}" for c in character_profiles(project,row))
    scene=scenes.get(row.get('sceneId'),{});prompt=f"单一连续画面的电影静帧，一个镜头一张图，不是分格漫画、拼图或分镜表。镜头：{row['description']}。角色外观：{profiles}。环境：{scene.get('description','')}。"
   if task['options'].get('promptMode')=='replace':prompt=task['instruction']+'。'
   prompt+=f"统一视觉风格：{style}。无字幕、无水印。{task['instruction'] if task['options'].get('promptMode')!='replace' else ''}"
   params={**{k:v for k,v in task['options'].items() if k not in ('stateId','promptMode')},'seed':(task['options']['seed']+i)%(2**32)}
   result.append({'id':row['id'],'identity':identity,'prompt':prompt,'parameters':params,**({k:row[k] for k in ('stateId','stateName')} if row.get('stateId') else {})})
  return result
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
