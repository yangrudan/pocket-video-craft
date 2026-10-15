"""Masked image editing: owns normalization, mask encoding, graph and RGBA proof."""
import copy,io,json,re,time,warnings
from pathlib import Path
from urllib.parse import urlencode
from errors import Problem,check
from media import inspect_media,MAX_MEDIA_BYTES
from comfy_transport import ComfyTransport

EDIT_STAGES=frozenset({'character_images','scene_images','storyboard_images'})
def pillow():
 try:
  from PIL import Image,ImageOps,ImageChops
 except ImportError:raise Problem('edit_dependency','局部编辑需要已有的 Pillow，请配置运行环境',503) from None
 return Image,ImageOps,ImageChops

def decode(raw):
 Image,ImageOps,_=pillow();facts=inspect_media(raw);check(facts['kind']=='image','编辑输入必须为图片')
 try:
  with warnings.catch_warnings():
   warnings.simplefilter('error',Image.DecompressionBombWarning)
   with Image.open(io.BytesIO(raw)) as image:
    check(image.width<=4096 and image.height<=4096 and image.width*image.height<=4300000,'编辑图片超过4096边长或4.3M像素预算');image.load();return ImageOps.exif_transpose(image).copy()
 except Problem:raise
 except Exception:raise Problem('edit_image_invalid','编辑图片解码失败或超过资源预算') from None

def png(image):
 data=io.BytesIO();image.save(data,format='PNG');return data.getvalue()

def verification(source,result,mask):
 Image,_,Chops=pillow();check(source.size==result.size,'编辑结果尺寸与原图不一致','edit_dimensions')
 delta=Chops.difference(source,result);coverage=mask.point(lambda v:255 if v==0 else 0);delta=Image.composite(delta,Image.new('RGBA',source.size,(0,0,0,0)),coverage)
 channels=delta.split();maximum=channels[0]
 for channel in channels[1:]:maximum=Chops.lighter(maximum,channel)
 changed=source.width*source.height-maximum.histogram()[0];protected=mask.histogram()[0]
 return {'protectedPixels':protected,'changedProtectedPixels':changed,'maxProtectedChannelDifference':maximum.getextrema()[1],'verified':changed==0,'hasProtectedRegion':protected>0}

class QwenEditAdapter(ComfyTransport):
 stages=EDIT_STAGES
 def __init__(self,url,template=None):
  super().__init__(url);self.template=json.loads(Path(template or Path(__file__).with_name('qwen-masked-api.json')).read_text());self.model=self.template['1']['inputs']['unet_name'];self.reference_limit=0
  check(self.template['16']['inputs']=={'destination':['13',0],'source':['11',0],'mask':['14',1],'x':0,'y':0,'resize_source':False},'编辑模板的蒙版合成连接不符')
  check(self.template['20']['inputs']=={'image':['16',0],'alpha':['13',1]} and self.template['12']['inputs']['images']==['20',0],'编辑模板的透明度或最终输出连接不符')
 def discover(self):
  pillow();info=self.json('/object_info')
  for node in self.template.values():
   kind=node['class_type'];check(kind in info,'编辑服务缺少节点：'+kind,'edit_contract')
   for name,spec in info[kind]['input'].get('required',{}).items():
    if spec[0]=='COMFY_AUTOGROW_V3':continue
    check(name in node['inputs'],'编辑模板缺少参数：'+kind+'/'+name,'edit_contract')
    if kind=='LoadImage' and name=='image':continue
    if isinstance(spec[0],list) and isinstance(node['inputs'][name],str):check(node['inputs'][name] in spec[0],'编辑服务没有模板所选参数：'+node['inputs'][name],'edit_contract')
  spec=info['TextEncodeQwenImage21']['input'].get('required',{}).get('images',[])
  if len(spec)>1 and isinstance(spec[1],dict):self.reference_limit=min(4,len(spec[1].get('template',{}).get('names',[])))
  self.available=True
 def public_config(self):return {'type':'qwen-masked-edit','baseUrl':self.base_url,'model':self.model,'available':self.available,'unavailableReason':self.unavailable_reason,'maskRequired':True,'referenceImagesSupported':self.reference_limit>0,'maxReferenceImages':self.reference_limit}
 def options(self,value,p,stage):
  check(self.available,'局部编辑服务不可用','provider_unavailable',503);check(isinstance(value,dict) and set(value)<= {'provider','sourcePath','maskPath','stateId','seed','feather'},'局部编辑参数无效');check(value.get('provider')=='qwen-edit','局部编辑模型选择无效')
  for key in ('sourcePath','maskPath'):check(isinstance(value.get(key),str) and re.fullmatch(r'media/[a-f0-9]{32}\.(png|jpg|webp)',value[key]),'编辑原图和蒙版须为本地图片')
  check('stateId' not in value or isinstance(value['stateId'],str),'角色阶段无效')
  seed=value.get('seed','42');check(type(seed) is int or isinstance(seed,str) and re.fullmatch(r'[0-9]{1,20}',seed),'编辑种子需为非负整数');seed=int(seed);check(0<=seed<=2**64-1,'编辑种子超出uint64范围')
  feather=value.get('feather',0);check(type(feather) is int and 0<=feather<=32,'蒙版内部过渡需为0至32像素')
  return {**value,'seed':str(seed),'feather':feather}
 def plan(self,task,p):
  check(task['stage'] in EDIT_STAGES and task['instruction'].strip(),'局部编辑需要图片阶段和修改要求');selected=task.get('itemId') or task.get('shotId');check(selected,'局部编辑只支持选择单张图片')
  a=p['artifacts'].get(task['stage']);check(a and a['approved'] and not a['stale'],'先完成并审批当前图片，再局部编辑','prerequisite_missing',409)
  identity='shotId' if task['stage']=='storyboard_images' else 'assetId';state=task['options'].get('stateId');matches=[f for f in a['value']['files'] if f.get(identity)==selected and f.get('stateId')==state and f['path']==task['options']['sourcePath']];check(len(matches)==1,'所选原图不是当前已审批的对应角色阶段或镜头','edit_source_changed',409)
  return {'source':matches[0],'identity':identity,'selected':selected}
 def local(self,directory,path):
  root=(Path(directory)/'media').resolve();file=(Path(directory)/path).resolve();check(file.is_relative_to(root) and file.is_file(),'编辑图片不存在或不属于本地素材');check(file.stat().st_size<=MAX_MEDIA_BYTES,'编辑图片超过16MiB预算');return file.read_bytes()
 def inputs(self,task,directory,encode=False):
  source_raw=self.local(directory,task['options']['sourcePath']);mask_raw=self.local(directory,task['options']['maskPath']);source=decode(source_raw);check(source.mode in ('RGB','RGBA','L','LA','P'),'编辑原图须为8-bit图片');source=source.convert('RGBA');mask_image=decode(mask_raw)
  check(source.width%32==0 and source.height%32==0 and min(source.size)>=256,'编辑原图宽高需为32倍数且至少256；不会自动缩放');check(mask_image.size==source.size,'蒙版尺寸必须与原图相同；不会自动拉伸')
  check(mask_raw.startswith(b'\x89PNG\r\n\x1a\n') and mask_image.mode in ('L','RGB','RGBA'),'蒙版必须为8-bit灰度或黑白RGB PNG')
  _,ImageOps,Chops=pillow()
  if mask_image.mode=='RGBA':check(mask_image.getchannel('A').getextrema()==(255,255),'蒙版必须不透明，白色编辑、黑色保护')
  if mask_image.mode in ('RGB','RGBA'):
   r,g,b=mask_image.convert('RGB').split();check(Chops.difference(r,g).getbbox() is None and Chops.difference(r,b).getbbox() is None,'蒙版RGB三通道必须一致')
  mask=mask_image.convert('L');check(mask.getextrema()[1]>0,'蒙版全黑，没有允许编辑的区域')
  if task['options'].get('feather',0):
   from PIL import ImageFilter
   blurred=mask.filter(ImageFilter.GaussianBlur(task['options']['feather'])).point(lambda v:max(0,min(255,round((v-128)*255/127))))
   mask=Chops.darker(mask,blurred);check(mask.getextrema()[1]>0,'选区太细，请减小内部过渡或扩大选区')
  if not encode:return source,mask,None,None
  encoded=source.copy();encoded.putalpha(ImageOps.invert(mask));return source,mask,png(source),png(encoded)
 def generate(self,task,p,directory,save_media,cancelled,progress):
  plan=self.plan(task,p);source,mask,source_png,mask_png=self.inputs(task,directory,encode=True);runs=[];files=[];start=time.monotonic();meta={'provider':'qwen-masked-edit','model':self.model,'baseUrl':self.base_url,'usage':{},'runs':runs,'elapsedSeconds':0,'finishReason':'running'}
  def report():meta['elapsedSeconds']=round(time.monotonic()-start,3);progress({'files':files},meta)
  def active():check(not cancelled(),'本地停止接纳编辑结果；远端任务可能继续','cancelled')
  while not self.lock.acquire(timeout=.25):active()
  try:
   active();normalized=save_media(source_png,'image/png');gray=save_media(png(mask),'image/png');server_mask=save_media(mask_png,'image/png')
   uploads={name:self.upload(raw,inspect_media(raw),task['id'],name) for name,raw in [('source',source_png),('mask',mask_png)]};g=copy.deepcopy(self.template);g['13']['inputs']['image']=uploads['source'];g['14']['inputs']['image']=uploads['mask'];g['4']['inputs'].update(prompt=task['instruction'],resolution=0);g['7']['inputs']['noise_seed']=int(task['options']['seed']);g['12']['inputs']['filename_prefix']='QwenMaskedAPI/local_'+task['id']
   run={'status':'submitting','sourcePath':task['options']['sourcePath'],'sourceSha256':plan['source']['sha256'],'normalizedSource':normalized,'grayMask':gray,'serverMask':server_mask,'seed':task['options']['seed'],'graph':g};runs.append(run);report();active();r=self.json('/prompt',{'prompt':g,'client_id':'local-edit-'+task['id']});pid=r.get('prompt_id');check(isinstance(pid,str) and re.fullmatch(r'[a-zA-Z0-9-]+',pid),'编辑服务未返回有效prompt_id');run.update(promptId=pid,status='submitted');report();deadline=time.monotonic()+900
   while True:
    active();check(time.monotonic()<deadline,'编辑等待超过900秒；保留任务ID，不会自动重放','edit_timeout');entry=self.json('/history/'+pid).get(pid)
    if entry:
     status=entry.get('status',{});run['remoteStatus']=copy.deepcopy(status)
     if status.get('status_str') in ('error','interrupted'):run['remoteOutcome']='failed'
     elif status.get('completed') and status.get('status_str')=='success':run['remoteOutcome']='succeeded'
     report();check(status.get('status_str') not in ('error','interrupted'),'编辑服务生成失败：'+json.dumps(status.get('messages',[]),ensure_ascii=False)[:1800],'edit_generation_failed')
     if status.get('completed'):
      check(status.get('status_str')=='success','编辑任务未成功','edit_generation_failed');items=entry.get('outputs',{}).get('12',{}).get('images',[]);check(len(items)==1 and isinstance(items[0],dict) and items[0].get('type')=='output','编辑最终节点12没有唯一输出','edit_output');run.update(status='remote_completed',output=items[0]);report()
      with self.open('/view?'+urlencode({k:items[0].get(k,'') for k in ('filename','subfolder','type')})) as response:raw=response.read(MAX_MEDIA_BYTES+1)
      active();check(raw.startswith(b'\x89PNG\r\n\x1a\n'),'编辑最终结果须为PNG');local=save_media(raw,'image/png',source.size);result=decode(raw).convert('RGBA');proof=verification(source,result,mask);run.update(verification=proof,status='completed' if proof['verified'] else 'verification_failed',sha256=local['sha256'])
      f={k:plan['source'][k] for k in ('assetId','shotId','stateId','stateName') if k in plan['source']};f.update(local,source=copy.deepcopy(run),prompt=task['instruction']);files.append(f);report();check(proof['verified'],'保护区RGBA像素发生变化，结果保留但不能审批','edit_protection_failed')
      files=[f for f in p['artifacts'][task['stage']]['value']['files'] if not (f.get(plan['identity'])==plan['selected'] and f.get('stateId')==task['options'].get('stateId'))]+files;meta.update(finishReason='complete',elapsedSeconds=round(time.monotonic()-start,3));return {'files':files},meta
    for _ in range(8):active();time.sleep(.25)
  finally:self.lock.release()
