"""Reference-conditioned full image generation on the existing Qwen Comfy service."""
import copy,io,json,re,time
from urllib.parse import urlencode
from errors import check
from artifacts import IMAGE_STAGES
from image_tasks import image_options,plan_images
from references import local,decode,select
from media import inspect_media,MAX_MEDIA_BYTES

class QwenReferenceAdapter:
 def __init__(self,edit):self.edit=edit
 @property
 def available(self):return self.edit.available and self.edit.reference_limit>0
 def options(self,value,p,stage):
  check(self.available,'Qwen图像服务不支持当前多参考图契约','provider_unavailable',503)
  check(value.get('steps',8)==8,'Qwen参考图生成使用已部署的固定8步采样模板');return image_options({'steps':8,**value},p,stage)
 def plan(self,task,p):
  jobs=plan_images(task,p);selected={r['id'] for r in task.get('references',[])}
  for job in jobs:
   job['references']=[r for r in select(p,task['stage'],item_id=job['id']) if r['id'] in selected]
  return jobs
 def generate(self,task,p,directory,save_media,cancelled,progress):
  from PIL import Image,ImageOps
  jobs=self.plan(task,p);files=[];runs=[];started=time.monotonic()
  meta={'provider':'comfy-qwen-reference','model':self.edit.model,'baseUrl':self.edit.base_url,'usage':{},'runs':runs,'finishReason':'running','elapsedSeconds':0}
  def report():meta['elapsedSeconds']=round(time.monotonic()-started,3);progress({'files':files},meta)
  def active():check(not cancelled(),'本地参考图生成已取消；远端任务可能继续','cancelled')
  for job in jobs:
   active();refs=job['references']
   while not self.edit.lock.acquire(timeout=.25):active()
   try:
    active();g=copy.deepcopy(self.edit.template)
    for key in ('13','14','16','20'):g.pop(key,None)
    g['12']['inputs'].update(images=['11',0],filename_prefix='QwenReference/local_'+task['id'])
    g['7']['inputs']['noise_seed']=job['parameters']['seed'];sources=[]
    for key in list(g['4']['inputs']):
     if key.startswith('images.'):del g['4']['inputs'][key]
    if not refs:
     g['21']={'class_type':'EmptySD3LatentImage','inputs':{'width':job['parameters']['width'],'height':job['parameters']['height'],'batch_size':1}}
     g['10']['inputs']['latent_image']=['21',0]
    for index,ref in enumerate(refs):
     image=decode(local(directory,ref));original=image.size
     if index==0:image=ImageOps.pad(image,(job['parameters']['width'],job['parameters']['height']),method=Image.Resampling.LANCZOS,color=(128,128,128))
     else:
      image.thumbnail((768,768),Image.Resampling.LANCZOS);image=ImageOps.pad(image,(max(32,round(image.width/32)*32),max(32,round(image.height/32)*32)),method=Image.Resampling.LANCZOS,color=(128,128,128))
     buf=io.BytesIO();image.save(buf,format='PNG');raw=buf.getvalue();normalized=save_media(raw,'image/png');uploaded=self.edit.upload(raw,inspect_media(raw),task['id'],'ref'+str(index+1));nid='13' if index==0 else str(100+index)
     g[nid]={'class_type':'LoadImage','inputs':{'image':uploaded}};g['4']['inputs']['images.image_'+str(index+1)]=[nid,0]
     sources.append({'id':ref['id'],'path':ref['path'],'sha256':ref['sha256'],'name':ref['name'],'role':ref['role'],'targetName':ref['targetName'],'description':ref['description'],'sourceUrl':ref['sourceUrl'],'binding':ref.get('binding'),'originalSize':original,'normalized':normalized})
    prompt=job['prompt']
    if refs:
     indexed=[{'imageIndex':i+1,**{k:r[k] for k in ('name','role','targetName','description','binding') if k in r}} for i,r in enumerate(refs)]
     prompt+='\n实际输入图片按序号对应：'+json.dumps(indexed,ensure_ascii=False)+'\n参考图只提供其绑定人物的身份外观或场景建筑。严格保留各人物原脸型、五官比例、发际线、发型和服装；不将两个人的脸混合或相互替换。参考照片本身、原背景及排版不属于输出内容。人物参考不意味着额外加入人物，场景图仍为空环境。'
     if task['stage']=='storyboard_images':prompt='将输入参考中的指定人物置于下述同一个场景，制作一次曝光的一张完整生活摄影画面。只表现一个确定瞬间，人物直接在这个场景中行动。\n'+prompt+'\n只输出一幅充满画幅的完整摄影画面；不要把参考人像和剧情画面分别展示，不要上下面板或先后动作对照。'
    g['4']['inputs'].update(prompt=prompt,resolution=0)
    run={'status':'submitting','provider':'comfy-qwen-reference','mode':'reference' if refs else 'text-to-image','itemId':job['id'],'references':sources,'prompt':prompt,'parameters':{**job['parameters'],'seed':job['parameters']['seed'],'sampling':'template ManualSigmas (8 steps)'},'graph':g};runs.append(run);report();active()
    response=self.edit.json('/prompt',{'prompt':g,'client_id':'local-reference-'+task['id']});pid=response.get('prompt_id');check(isinstance(pid,str) and re.fullmatch(r'[a-zA-Z0-9-]+',pid),'参考图服务没有返回有效任务ID');run.update(promptId=pid,status='submitted');report();deadline=time.monotonic()+900
    while True:
     active();check(time.monotonic()<deadline,'参考图生成等待超过900秒；不会自动重放','reference_timeout');entry=self.edit.json('/history/'+pid).get(pid)
     if entry:
      status=entry.get('status',{});run['remoteStatus']=status
      if status.get('status_str') in ('error','interrupted'):run['remoteOutcome']='failed'
      elif status.get('completed') and status.get('status_str')=='success':run['remoteOutcome']='succeeded'
      report();check(status.get('status_str') not in ('error','interrupted'),'Qwen参考图生成失败：'+json.dumps(status.get('messages',[]),ensure_ascii=False)[:1800],'reference_generation_failed')
      if status.get('completed'):
       check(status.get('status_str')=='success','参考图生成未成功');items=entry.get('outputs',{}).get('12',{}).get('images',[]);check(len(items)==1 and items[0].get('type')=='output','参考图生成没有唯一最终PNG');run.update(status='remote_completed',output=items[0]);report()
       with self.edit.open('/view?'+urlencode({k:items[0].get(k,'') for k in ('filename','subfolder','type')})) as response:raw=response.read(MAX_MEDIA_BYTES+1)
       active();check(raw.startswith(b'\x89PNG\r\n\x1a\n'),'参考图生成结果不是PNG');saved=save_media(raw,'image/png',(job['parameters']['width'],job['parameters']['height']));run.update(status='completed',sha256=saved['sha256'])
       files.append({job['identity']:job['id'],**{k:job[k] for k in ('stateId','stateName') if k in job},**saved,'source':copy.deepcopy(run),'prompt':prompt});report();break
     for _ in range(8):active();time.sleep(.25)
   finally:self.edit.lock.release()
  selected=task.get('itemId') or task.get('shotId')
  if selected:
   identity=IMAGE_STAGES[task['stage']][2];old=p['artifacts'].get(task['stage'],{});previous=[] if old.get('stale') else old.get('value',{}).get('files',[]);state=task['options'].get('stateId');files=[f for f in previous if not (f.get(identity)==selected and (not state or f.get('stateId')==state))]+files
  meta.update(finishReason='complete',elapsedSeconds=round(time.monotonic()-started,3));return {'files':files},meta
