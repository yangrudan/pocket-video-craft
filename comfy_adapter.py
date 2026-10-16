"""Owner of the deployed MiniMax ComfyUI API graph and asynchronous job protocol."""
import copy, json, re, time
from pathlib import Path
from urllib.parse import urlencode
from errors import Problem, check
from media import inspect_media, MAX_MEDIA_BYTES
from artifacts import character_profiles, VIDEO_INPUTS


from comfy_transport import ComfyTransport

class ComfyAdapter(ComfyTransport):
 stages=frozenset({'video'})
 def __init__(self,url,template=None):
  super().__init__(url)
  self.template=json.loads(Path(template or Path(__file__).with_name('comfy-minimax-api.json')).read_text())
  self.nodes={}
  for kind in ('UNETLoader','CLIPLoader','MiniMaxH3TurboLoRA','MiniMaxH3ImageToVideo','RandomNoise','BasicScheduler','SaveVideo'):
   ids=[k for k,v in self.template.items() if v['class_type']==kind];check(len(ids)==1,'视频模板缺少唯一节点：'+kind);self.nodes[kind]=ids[0]
  self.model=self.template[self.nodes['UNETLoader']]['inputs']['unet_name'];self.lora=self.template[self.nodes['MiniMaxH3TurboLoRA']]['inputs']['lora_name']
 def discover(self):
  info=self.json('/object_info')
  for node in self.template.values():
   kind=node['class_type'];check(kind in info,'ComfyUI缺少节点：'+kind,'comfy_contract')
   required=info[kind]['input'].get('required',{})
   check(set(required)<=set(node['inputs']),'模板缺少节点必填参数：'+kind,'comfy_contract')
   for name,spec in required.items():
    value=node['inputs'].get(name)
    if isinstance(spec[0],list) and isinstance(value,str):check(value in spec[0],'ComfyUI没有模板选择的模型或参数：'+value,'comfy_contract')
  optional=info['MiniMaxH3ImageToVideo']['input'].get('optional',{})
  check({'first_frame','last_frame'}<=set(optional),'部署节点没有首尾帧输入','comfy_contract')
  self.available=True
 def public_config(self):return {'type':'comfy-minimax','baseUrl':self.base_url,'model':self.model,'lora':self.lora,'available':self.available,'unavailableReason':self.unavailable_reason,'firstFrameSupported':True,'lastFrameSupported':True}
 def options(self,value,p):
  check(isinstance(value,dict) and set(value)<= {'width','height','steps','seed','frameMode','frames','shotIds','promptMode'},'视频参数无效')
  size=(576,1024) if p['artifacts'].get('direction',{}).get('value',{}).get('ratio')=='9:16' else (1344,768)
  v={'width':size[0],'height':size[1],'steps':6,'seed':42,'frameMode':'none','frames':{},**value}
  for k in ('width','height'):check(type(v[k]) is int and 224<=v[k]<=1536 and v[k]%32==0,'视频尺寸需为224至1536之间的32倍数')
  check(v['width']*v['height']<=1344*768,'视频尺寸超过当前约1M像素资源预算')
  check(type(v['steps']) is int and 4<=v['steps']<=8,'Turbo步数需为4至8');check(type(v['seed']) is int and 0<=v['seed']<=2**32-1,'视频种子无效')
  check(v['frameMode'] in ('none','storyboard','custom'),'首尾帧模式无效');check(isinstance(v['frames'],dict),'首尾帧映射无效')
  ids={s['id'] for s in p['artifacts']['storyboard']['value']['shots']}
  check(v.get('promptMode','append') in ('append','replace'),'视频提示词模式无效')
  if 'shotIds' in v:
   selected=v['shotIds'];check(isinstance(selected,list) and 0<len(selected)<=20 and all(isinstance(s,str) and s in ids for s in selected) and len(set(selected))==len(selected),'所选视频镜头列表无效')
  for sid,frames in v['frames'].items():
   check(sid in ids and isinstance(frames,dict) and set(frames)<= {'first','last'},'首尾帧镜头或字段无效')
   for path in frames.values():check(isinstance(path,str) and re.fullmatch(r'media/[a-f0-9]{32}\.(png|jpg|webp)',path) is not None,'首尾帧必须为本地图片')
  check(v['frameMode']=='custom' or not v['frames'],'显式首尾帧仅用于自选模式')
  return v
 def plan(self,task,p):
  check(self.available,'ComfyUI服务尚未成功验证','provider_unavailable',503)
  shots=p['artifacts']['storyboard']['value']['shots'];sid=task.get('shotId')
  check(not (sid and 'shotIds' in task['options']),'单镜头和镜头列表不能同时指定')
  if sid:shots=[s for s in shots if s['id']==sid]
  elif 'shotIds' in task['options']:
   by_id={s['id']:s for s in shots};shots=[by_id[id] for id in task['options']['shotIds']]
  if task['options'].get('promptMode')=='replace':check(len(shots)==1 and task['instruction'].strip(),'替换视频提示词需选择单镜头并填写完整描述')
  check(0<len(shots)<=20,'单任务支持1至20个镜头；更多镜头请逐项生成')
  options=task['options'];pictures=p['artifacts'].get('storyboard_images');by_id={}
  if pictures and pictures['approved'] and not pictures['stale']:by_id={f['shotId']:f['path'] for f in pictures['value']['files']}
  scenes={r['id']:r for r in p['artifacts'].get('scenes',{}).get('value',{}).get('scenes',[])}
  jobs=[]
  for i,s in enumerate(shots):
   frames={}
   if options['frameMode']=='storyboard':check(s['id'] in by_id,'镜头 '+s['id']+' 缺少已审批分镜图，请先生成图片或选择文生视频');frames={'first':by_id[s['id']]}
   if options['frameMode']=='storyboard' and not s.get('characterIds'):frames['last']=by_id[s['id']]
   elif options['frameMode']=='custom':frames=options['frames'].get(s['id'],{})
   check(s['duration']<=15,'MiniMax当前接入仅生成不超过15秒的单镜头，请拆分长镜头')
   requested=max(5,round(s['duration']*24));length=requested+(5-requested%17)%17
   prompt=s['description']+'\nStyle: '+p['artifacts'].get('direction',{}).get('value',{}).get('style','写实')
   prompt+='\nCharacters: '+'; '.join(c['name']+': '+c['description'] for c in character_profiles(p,s))
   if not frames:prompt+='\nScene: '+scenes.get(s.get('sceneId'),{}).get('description','')
   else:prompt+='\nUse the reference image for the environment, composition and subject count. One continuous shot, no cuts, no scene transitions. Keep each character appearance bound to its own named subject.'
   sound=p['artifacts'].get('sound',{});audio=''
   if sound.get('approved') and not sound.get('stale'):
    audio=sound.get('value',{}).get('notes','')+'\n'+'\n'.join(c['description'] for c in sound.get('value',{}).get('cues',[]) if c['shotId']==s['id'])
   prompt+='\nDialogue / audio: '+s.get('dialogue','')+'\nAudio direction: '+audio+'\n'+task['instruction']
   if options.get('promptMode')=='replace':prompt=task['instruction']+'\nStyle: '+p['artifacts'].get('direction',{}).get('value',{}).get('style','写实')
   if not s.get('characterIds'):prompt+='\nThis shot contains no people, faces, bodies, silhouettes or portraits. Show only the specified environment and objects for the entire duration. One continuous shot, no cuts or phone conversations.'
   jobs.append({'shotId':s['id'],'prompt':prompt,'frames':frames,'parameters':{k:options[k] for k in ('width','height','steps')},'seed':(options['seed']+i)%(2**32),'length':length,'requestedDuration':s['duration'],'generatedDuration':length/24})
  return jobs
 def graph(self,job,task_id,uploads):
  g=copy.deepcopy(self.template)
  def inputs(kind):return g[self.nodes[kind]]['inputs']
  inputs('MiniMaxH3ImageToVideo').update(prompt=job['prompt'],width=job['parameters']['width'],height=job['parameters']['height'],length=job['length'])
  inputs('RandomNoise')['noise_seed']=job['seed'];inputs('BasicScheduler')['steps']=job['parameters']['steps'];inputs('SaveVideo').update(filename_prefix='video/local_studio_'+task_id,format='mp4',codec='h264')
  for name,file in uploads.items():
   nid='studio_'+name;g[nid]={'class_type':'LoadImage','inputs':{'image':file}};inputs('MiniMaxH3ImageToVideo')[name+'_frame']=[nid,0]
  return g
 def local_frame(self,directory,path):
  root=(Path(directory)/'media').resolve();file=(Path(directory)/path).resolve();check(file.is_relative_to(root) and file.is_file(),'首尾帧文件不存在或路径无效')
  check(file.stat().st_size<=MAX_MEDIA_BYTES,'首尾帧文件过大');raw=file.read_bytes();facts=inspect_media(raw);check(facts['kind']=='image','首尾帧必须是图片')
  return raw,facts
 def generate(self,task,p,directory,save_media,cancelled,progress):
  jobs=self.plan(task,p);files=[];runs=[];started=time.monotonic()
  meta={'provider':'comfy-minimax','baseUrl':self.base_url,'model':self.model,'lora':self.lora,'usage':{},'runs':runs,'elapsedSeconds':0,'finishReason':'running'}
  def report():meta['elapsedSeconds']=round(time.monotonic()-started,3);progress({'files':files},meta)
  for job in jobs:
   while not self.lock.acquire(timeout=.25):check(not cancelled(),'本地视频任务已取消','cancelled')
   try:
    check(not cancelled(),'本地视频任务已取消','cancelled');uploads={};sources={}
    for name,path in job['frames'].items():
     raw,facts=self.local_frame(directory,path);uploads[name]=self.upload(raw,facts,task['id'],name);sources[name]={'path':path,'sha256':facts['sha256'],'uploadedName':uploads[name]}
    graph=self.graph(job,task['id'],uploads)
    run={'shotId':job['shotId'],'status':'submitting','prompt':job['prompt'],'parameters':{**job['parameters'],'seed':job['seed'],'frames':job['length']},'referenceFrames':sources,'requestedDuration':job['requestedDuration'],'generatedDuration':job['generatedDuration'],'graph':graph};runs.append(run);report()
    check(not cancelled(),'本地视频任务已取消','cancelled')
    response=self.json('/prompt',{'prompt':graph,'client_id':'local-studio-'+task['id']});pid=response.get('prompt_id')
    check(isinstance(pid,str) and re.fullmatch(r'[a-zA-Z0-9-]+',pid),'ComfyUI未返回有效prompt_id','comfy_submission');run.update(promptId=pid,status='submitted');report();deadline=time.monotonic()+1800
    while True:
     check(not cancelled(),'本地停止接纳视频；远端生成可能继续。','cancelled');check(time.monotonic()<deadline,'视频任务超过30分钟等待预算；不会自动重放，请检查ComfyUI任务。','comfy_timeout')
     history=self.json('/history/'+pid);entry=history.get(pid)
     if entry:
      status=entry.get('status',{});check(status.get('status_str')!='error','ComfyUI报告生成失败：'+json.dumps(status.get('messages',[]),ensure_ascii=False)[:2000],'comfy_generation_failed')
      if status.get('completed'):
       output=entry.get('outputs',{}).get(self.nodes['SaveVideo'],{});items=output.get('images',[])+output.get('videos',[])
       check(len(items)==1 and isinstance(items[0],dict) and items[0].get('type')=='output' and str(items[0].get('filename','')).endswith('.mp4'),'SaveVideo没有返回唯一MP4','comfy_output')
       source=items[0];run.update(status='remote_completed',output=source);report()
       query=urlencode({k:source.get(k,'') for k in ('filename','subfolder','type')})
       with self.open('/view?'+query) as r:raw=r.read(MAX_MEDIA_BYTES+1)
       check(not cancelled(),'本地视频任务已取消','cancelled');local=save_media(raw,'video/mp4');run.update(status='completed',sha256=local['sha256']);files.append({'shotId':job['shotId'],**local,'source':copy.deepcopy(run)});report();break
     for _ in range(8):
      check(not cancelled(),'本地视频任务已取消；远端可能继续','cancelled');time.sleep(.25)
   finally:self.lock.release()
  selected={task['shotId']} if task.get('shotId') else set(task['options'].get('shotIds',[]))
  if selected:
   artifact=p['artifacts'].get('video',{});old=[] if artifact.get('stale') else artifact.get('value',{}).get('files',[]);files=[f for f in old if f['shotId'] not in selected]+files
  meta.update(finishReason='complete',elapsedSeconds=round(time.monotonic()-started,3));return {'files':files},meta
