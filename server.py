#!/usr/bin/env python3
"""Local drama creation workflow and agent management."""
import argparse, base64, gzip, hashlib, concurrent.futures, copy, json, os, re, sqlite3, subprocess, tempfile, threading, time, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as StandardHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parent
STAGES = {
 'direction': {'label':'艺术方向', 'agent':'director', 'deps':[]},
 'script': {'label':'多集剧本', 'agent':'writer', 'deps':[]},
 'characters': {'label':'角色档案', 'agent':'character', 'deps':['script']},
 'character_images': {'label':'角色设定图','agent':'character','deps':['characters']},
 'scenes': {'label':'场景档案', 'agent':'scene', 'deps':['script']},
 'scene_images': {'label':'场景图','agent':'scene','deps':['scenes']},
 'storyboard': {'label':'分镜', 'agent':'writer', 'deps':['script','characters','scenes']},
 'storyboard_images': {'label':'分镜图','agent':'animator','deps':['storyboard']},
 'video': {'label':'镜头生成', 'agent':'animator', 'deps':['storyboard']},
 'sound': {'label':'声音方案', 'agent':'sound', 'deps':['storyboard']},
 'assemble': {'label':'成片合成', 'agent':'editor', 'deps':['storyboard'],'mediaDeps':['video','storyboard_images']},
}
DEFAULTS = [
 ('director','艺术总监','确定视觉风格、画幅、节奏和创作约束。'),
 ('writer','编剧','写多集剧本与分镜，保持人物动机、对白和跨集连续性。'),
 ('character','角色设计师','提取并维护具有稳定ID的角色档案与视觉参考。'),
 ('scene','场景师','提取并维护具有稳定ID的场景、光照和环境设定。'),
 ('animator','动画师','按已审批分镜与参考资产生成镜头素材。'),
 ('editor','剪辑师','按镜头顺序和时长合成本地 MP4。'),
 ('sound','音效师','规划对白、旁白、配乐与音效。'),
]
from artifacts import SCHEMAS, MEDIA_TYPES, validate, TEXT_INPUTS, IMAGE_INPUTS, VIDEO_INPUTS, PRODUCTION_INPUTS, input_stamp, IMAGE_STAGES
from errors import Problem, check
from vllm_adapter import VllmAdapter
from zimage_adapter import ZImageAdapter
from media import inspect_media
from comfy_adapter import ComfyAdapter
from qwen_edit_adapter import QwenEditAdapter
from automation import Automation, public_run
from references import validate_rows,stamp as reference_stamp,select as select_references,local as reference_bytes,binding as reference_binding
from qwen_reference_adapter import QwenReferenceAdapter
from references import enabled as has_references

def ident(): return uuid.uuid4().hex

STATIC_TYPES={'index.html':'text/html; charset=utf-8','app.js':'text/javascript; charset=utf-8','style.css':'text/css; charset=utf-8'}
class ThreadingHTTPServer(StandardHTTPServer):
 def __init__(self,*args,**kwargs):
  # Immutable per server lifetime; a code update takes effect on restart.
  self.assets={name:(raw,'"'+hashlib.sha256(raw).hexdigest()+'"') for name in STATIC_TYPES for raw in [(ROOT/name).read_bytes()]}
  super().__init__(*args,**kwargs)

def workspace_media(file):
 value={k:v for k,v in file.items() if k not in ('source','prompt')}
 facts={k:file['source'][k] for k in ('parameters','verification') if k in file.get('source',{})}
 if file.get('source',{}).get('references'):facts['referenceNames']=[r['name'] for r in file['source']['references']]
 if facts:value['source']=facts
 return value

def workspace_project(p):
 value={k:v for k,v in p.items() if k not in ('history','referenceHistory')}
 if p.get('references'):value['referenceBindings']={r['id']:reference_binding(r,p) for r in p['references']}
 value['artifacts']={}
 for stage,artifact in p['artifacts'].items():
  v=artifact['value']
  if 'files' in v:v={**v,'files':[workspace_media(f) for f in v['files']]}
  value['artifacts'][stage]={**artifact,'value':v}
 return value

def workspace_task(t):
 value={k:v for k,v in t.items() if k not in ('inputStamp','agent','generation','result')};value['agent']={k:t['agent'][k] for k in ('id','name')}
 value['hasResult']=t.get('result') is not None
 value['result']={'files':[workspace_media(f) for f in t['result']['files']]} if t.get('result') and 'files' in t['result'] else None
 if t.get('generation'):value['generation']={k:v for k,v in t['generation'].items() if k!='runs'}
 return value

class Studio:
 def __init__(self, directory, vllm=None, image=None, video=None, image_edit=None):
  self.vllm=vllm;self.image=image;self.video=video;self.image_edit=image_edit;self.reference_image=QwenReferenceAdapter(image_edit) if image_edit else None
  self.directory=Path(directory);self.directory.mkdir(parents=True,exist_ok=True);(self.directory/'media').mkdir(exist_ok=True)
  self.lock=threading.RLock();self.pool=concurrent.futures.ThreadPoolExecutor(max_workers=2)
  self.db=sqlite3.connect(self.directory/'studio.sqlite',check_same_thread=False)
  self.db.execute('CREATE TABLE IF NOT EXISTS records (kind TEXT, id TEXT, value TEXT, PRIMARY KEY(kind,id))')
  with self.lock:
   for aid,name,prompt in DEFAULTS:
    if not self.get('agent',aid,optional=True):self.put('agent',aid,{'id':aid,'name':name,'prompt':prompt,'enabled':True,'model':'','skills':[]})
   for task in self.list('task'):
    if task['status'] in ('queued','running'):
     task.update(status='failed',error='服务重启：未重放远端生成请求，请检查服务端后手动重试。');self.put('task',task['id'],task)
   self.automation=Automation(self)
 def get(self,kind,id,optional=False):
  with self.lock:r=self.db.execute('SELECT value FROM records WHERE kind=? AND id=?',(kind,id)).fetchone()
  if not r:
   if optional:return None
   raise Problem('not_found','记录不存在',404)
  return json.loads(r[0])
 def put(self,kind,id,value):
  self.db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?)',(kind,id,json.dumps(value,ensure_ascii=False,allow_nan=False)));self.db.commit()
 def list(self,kind):
  with self.lock:return [json.loads(r[0]) for r in self.db.execute('SELECT value FROM records WHERE kind=? ORDER BY rowid DESC',(kind,))]
 def project(self,title,brief):
  check(isinstance(title,str) and 0<len(title.strip())<=200,'项目名需为1至200字');check(isinstance(brief,str) and len(brief)<=100000,'创意输入无效')
  p={'id':ident(),'title':title.strip(),'brief':brief,'revision':0,'artifacts':{},'history':[],'messages':[],'createdAt':time.time()}
  with self.lock:self.put('project',p['id'],p)
  return p
 def references(self,pid,body):
  check(isinstance(body,dict) and set(body)<= {'revision','references'},'参考图请求无效')
  with self.lock:
   p=self.get('project',pid);check(type(body.get('revision')) is int and body['revision']==p['revision'],'项目已更新，请刷新后重试','revision_conflict',409)
   check(not self.automation.active(pid),'请先停止自动流程，再保存参考图','automation_active',409)
   rows=validate_rows(body.get('references'),p,self.directory);before=reference_stamp(p)
   if p.get('references'):p.setdefault('referenceHistory',[]).append({'revision':p['revision'],'references':copy.deepcopy(p['references'])})
   p['references']=rows;p['revision']+=1
   if before!=reference_stamp(p):
    for stage,a in p['artifacts'].items():
     if stage in IMAGE_STAGES or stage in ('video','assemble'):a['stale']=True
   self.put('project',pid,p);self.invalidate_pending(p);return workspace_project(p)
 def invalidate(self,p,stage):
  affected={stage}
  while True:
   more={k for k,v in STAGES.items() if (set(PRODUCTION_INPUTS.get(k,v['deps']+v.get('mediaDeps',[])))-{k}) & affected}
   if more<=affected:break
   affected|=more
  for key in affected-{stage}:
   if key in p['artifacts']:p['artifacts'][key]['stale']=True
 def artifact(self,pid,stage,value,expected=None,source='manual'):
  check(stage in SCHEMAS,'未知产物阶段')
  with self.lock:
   p=self.get('project',pid)
   if expected is not None:check(expected==p['revision'],'项目已更新，请刷新后重试','revision_conflict',409)
   self.dependencies(p,stage)
   validate(stage,value,p)
   if stage=='video' or stage in IMAGE_STAGES:
    for f in value['files']:
     check(isinstance(f.get('path'),str) and re.fullmatch(r'media/[a-f0-9]{32}\.(?:png|jpg|webp|mp4)',f['path']) is not None,'素材身份不是本地上传的资源')
     file=(self.directory/f['path']).resolve()
     check(file.is_relative_to((self.directory/'media').resolve()) and file.is_file(),'素材尚未上传到本地')
     check(f.get('kind')==MEDIA_TYPES[f['mimeType']][1],'素材类型不匹配')
   self.invalidate(p,stage);p['revision']+=1
   previous=p['artifacts'].get(stage)
   if previous:p['history'].append({'stage':stage,**previous})
   p['artifacts'][stage]={'value':copy.deepcopy(value),'approved':True,'stale':False,'revision':p['revision'],'source':source}
   self.put('project',pid,p)
   self.invalidate_pending(p,source)
   return p
 def invalidate_pending(self,p,source=None):
  for t in self.list('task'):
   if t.get('projectId')==p['id'] and t.get('status')=='awaiting_approval' and t['id']!=source and not self.inputs_current(t,p):
    t.update(status='stale',error='任务所用输入已更新；旧输出保留，请使用当前输入重试。');self.put('task',t['id'],t)
 def dependencies(self,p,stage):
  missing=[dep for dep in STAGES[stage]['deps'] if not (p['artifacts'].get(dep) and p['artifacts'][dep]['approved'] and not p['artifacts'][dep]['stale'])]
  if missing:raise Problem('prerequisite_missing','请先完成并审批：'+ '、'.join(STAGES[k]['label'] for k in missing),409,{'blockingStages':missing})
 def check_run(self,p,stage,tasks=None,agents=None,provider=None):
  self.dependencies(p,stage);agent=agents[STAGES[stage]['agent']] if agents is not None else self.get('agent',STAGES[stage]['agent']);check(agent['enabled'],'该 Agent 已禁用','agent_disabled',409)
  pending=next((t for t in (tasks if tasks is not None else self.list('task')) if t.get('projectId')==p['id'] and t.get('stage')==stage and t['status'] in ('queued','running','awaiting_approval')),None)
  if pending:raise Problem('task_exists','已有同阶段任务，请先查看任务进度或审批结果',409,{'taskId':pending['id']})
  if provider is None and stage in IMAGE_STAGES:
   select_references(p,stage)
   if has_references(p):
    check(self.reference_image is not None and self.reference_image.available,'已启用参考图，需要可用的Qwen图像服务','provider_unconfigured',409);provider=self.reference_image
  if provider is not None:check(provider.available,'所选生成服务不可用','provider_unconfigured',409)
  if stage!='assemble':check((provider is not None and provider.available) or (self.video is not None and stage in self.video.stages and self.video.available) or (self.image is not None and stage in self.image.stages and self.image.api_name is not None) or (self.vllm is not None and getattr(self.vllm,'available',True) and stage in self.vllm.stages) or bool(os.environ.get('STUDIO_GATEWAY_URL')), '此阶段未配置可用生成服务','provider_unconfigured',409)
  return agent
 def project_state(self,p,tasks=None,agents=None):
  readiness={}
  for stage in STAGES:
   try:self.check_run(p,stage,tasks,agents);readiness[stage]={'ready':True,'reason':'','blockingStages':[]}
   except Problem as e:readiness[stage]={'ready':False,'reason':e.message,'code':e.code,**e.details}
  return {**p,'stageReadiness':readiness}
 def snapshot(self,view='full'):
  check(view in ('full','workspace'),'未知状态视图')
  with self.lock:
   projects=self.list('project');agents=self.list('agent');tasks=self.list('task');agent_map={a['id']:a for a in agents}
   runs=self.list('automation')
   if view=='workspace':
    latest={}
    for run in runs:latest.setdefault(run['projectId'],public_run(run))
    runs=list(latest.values())
   return {'automations':runs, 'phaseProposals':self.list('phase_proposal'),'projects':[self.project_state(workspace_project(p) if view=='workspace' else p,tasks,agent_map) for p in projects],'agents':agents,'tasks':[workspace_task(t) for t in tasks] if view=='workspace' else tasks,'stages':STAGES,'schemas':SCHEMAS,'providerConfigured':self.vllm is not None or bool(os.environ.get('STUDIO_GATEWAY_URL')),'textProvider':self.vllm.public_config() if self.vllm else None,'mediaProviderConfigured':self.video is not None and self.video.available or bool(os.environ.get('STUDIO_GATEWAY_URL')),'videoProvider':self.video.public_config() if self.video else None,'imageProvider':self.image.public_config() if self.image else None,'imageEditProvider':self.image_edit.public_config() if self.image_edit else None}
 def capture_inputs(self,task,p):
  stage=task['stage']
  if stage=='assemble':keys=['direction','storyboard',task['options']['mediaSource'],'assemble'];scope='artifacts';agent_id=None
  elif self.video is not None and stage in self.video.stages:keys=VIDEO_INPUTS;scope='artifacts';agent_id=None
  elif stage in IMAGE_STAGES:keys=IMAGE_INPUTS[stage];scope='artifacts';agent_id=None
  elif self.vllm is not None and stage in self.vllm.stages:keys=TEXT_INPUTS[stage];scope='agent';agent_id=task['agentId']
  else:keys=list(p['artifacts']);scope='whole-project';agent_id=None
  return {'scope':scope,'keys':keys,'agentId':agent_id,'value':input_stamp(p,keys,agent_id,scope=='whole-project'),**({'projectRevision':p['revision']} if scope=='whole-project' else {})}
 def inputs_current(self,task,p):
  stamp=task.get('inputStamp')
  if not stamp:return p['revision']==task['projectRevision']
  if stamp['scope']=='whole-project' and stamp['projectRevision']!=p['revision']:return False
  return stamp['value']==input_stamp(p,stamp['keys'],stamp['agentId'],stamp['scope']=='whole-project')

 def enqueue(self,pid,stage,instruction='',shot_id=None,options=None,item_id=None,automation_id=None):
  check(stage in STAGES,'未知制作阶段');check(isinstance(instruction,str) and len(instruction)<=10000,'指令过长')
  with self.lock:
   active=self.automation.active(pid)
   check(not active or active['id']==automation_id,'请先停止此项目的自动流程，再单独生成','automation_active',409)
   check(sum(t['status'] in ('queued','running') for t in self.list('task'))<16,'本地队列已满','capacity',429)
   p=self.get('project',pid);editing=isinstance(options,dict) and options.get('provider')=='qwen-edit';references=[] if editing else select_references(p,stage,item_id=item_id,shot_id=shot_id);using_references=stage in IMAGE_STAGES and not editing and has_references(p);provider=self.image_edit if editing else self.reference_image if using_references else self.image
   check(not editing or stage in IMAGE_STAGES,'局部编辑仅支持图片阶段');check(not editing or provider is not None,'局部编辑服务未配置','provider_unconfigured',409)
   agent=self.check_run(p,stage,provider=provider if editing or using_references else None);aid=STAGES[stage]['agent']
   if shot_id is not None:
    check(stage in ('video','storyboard_images') and shot_id in {s['id'] for s in p['artifacts']['storyboard']['value']['shots']},'局部重做镜头不存在')
   check(item_id is None or (stage in IMAGE_STAGES and isinstance(item_id,str)),'资产选择仅支持图片阶段')
   if stage in IMAGE_STAGES:
    check(provider is not None,'图片服务未配置','provider_unconfigured',409);parsed_options=provider.options(options if options is not None else {},p,stage)
   elif stage=='video' and self.video is not None:parsed_options=self.video.options(options or {},p)
   elif stage=='assemble':
    check(isinstance(options or {},dict) and set(options or {})<= {'mediaSource','keepAudio'},'合成参数无效');parsed_options={'mediaSource':(options or {}).get('mediaSource','video'),'keepAudio':(options or {}).get('keepAudio',False)};check(type(parsed_options['keepAudio']) is bool,'keepAudio必须为布尔值');check(not parsed_options['keepAudio'] or parsed_options['mediaSource']=='video','图片粗剪不支持保留音轨');self.assembly_media(p,parsed_options['mediaSource'])
   else:check(not options,'此阶段不接受图片/合成参数');parsed_options={}
   task={'id':ident(),'projectId':pid,'stage':stage,'agentId':aid,'agent':agent,'projectRevision':p['revision'],'status':'queued','instruction':instruction,'shotId':shot_id,'itemId':item_id,'options':parsed_options,'createdAt':time.time(),'result':None,'error':None}
   if references:task['references']=copy.deepcopy(references)
   if using_references:task['imageBackend']='qwen-reference'
   if automation_id:task['automationId']=automation_id
   task['inputStamp']=self.capture_inputs(task,p)
   if stage in IMAGE_STAGES:
    provider.plan(task,p)
    if editing:provider.inputs(task,self.directory)
   for ref in references:reference_bytes(self.directory,ref)
   if stage=='video' and self.video is not None:
    for job in self.video.plan(task,p):
     for path in job['frames'].values():self.video.local_frame(self.directory,path)
   self.put('task',task['id'],task);self.pool.submit(self.execute,task['id'],copy.deepcopy(p));return task
 def apply_phase_proposal(self,pid,proposal_id,expected):
  with self.lock:
   proposal=self.get('phase_proposal',proposal_id);p=self.get('project',pid)
   check(proposal['projectId']==pid and proposal['status']=='pending','阶段建议已应用或不属于此项目')
   check(expected==p['revision']==proposal['baseRevision'],'项目已更新，不能应用旧阶段建议','revision_conflict',409)
   # Validate both changes before persisting a single project record.
   for stage in ('characters','storyboard'):
    self.dependencies(p,stage);value=proposal[stage];validate(stage,value,p)
    previous=p['artifacts'].get(stage)
    if previous:p['history'].append({'stage':stage,**copy.deepcopy(previous)})
    self.invalidate(p,stage);p['revision']+=1
    p['artifacts'][stage]={'value':copy.deepcopy(value),'approved':True,'stale':False,'revision':p['revision'],'source':'phase-review:'+proposal_id}
   self.put('project',pid,p);self.invalidate_pending(p)
   proposal['status']='applied';self.put('phase_proposal',proposal_id,proposal);return p
 def cancelled(self,tid):return self.get('task',tid)['status']=='cancelled'
 def execute(self,tid,p):
  with self.lock:
   task=self.get('task',tid)
   if task['status']=='cancelled':return
   task['status']='running';self.put('task',tid,task)
  try:
   if task['stage']=='assemble':value=self.assemble(task,p)
   elif self.video is not None and task['stage'] in self.video.stages:
    value,generation=self.video.generate(task,p,self.directory,self.save_media_bytes,lambda:self.cancelled(tid),lambda value,meta:self.media_progress(tid,value,meta));task['generation']=generation
    validate(task['stage'],value,p)
   elif task['stage'] in IMAGE_STAGES and task['options'].get('provider')=='qwen-edit':
    value,generation=self.image_edit.generate(task,p,self.directory,self.save_media_bytes,lambda:self.cancelled(tid),lambda value,meta:self.media_progress(tid,value,meta));task['generation']=generation
    validate(task['stage'],value,p)
   elif task.get('imageBackend')=='qwen-reference':
    value,generation=self.reference_image.generate(task,p,self.directory,self.save_media_bytes,lambda:self.cancelled(tid),lambda value,meta:self.media_progress(tid,value,meta));task['generation']=generation
    validate(task['stage'],value,p)
   elif self.image is not None and task['stage'] in self.image.stages:
    value,generation=self.image.generate(task,p,self.save_media_bytes,lambda:self.cancelled(tid),lambda value,meta:self.media_progress(tid,value,meta));task['generation']=generation
    validate(task['stage'],value,p)
   else:
    if self.vllm is not None and task['stage'] in self.vllm.stages:
     value, generation=self.vllm.generate(task,p,self.directory) if task.get('references') else self.vllm.generate(task,p)
     task['generation']=generation
    else:
     req={'version':1,'taskId':tid,'stage':task['stage'],'agent':task['agent'],'instruction':task['instruction'],'shotId':task['shotId'],'project':{k:v for k,v in p.items() if k not in ('history','messages')},'recentMessages':p['messages'][-20:],'outputSchema':SCHEMAS[task['stage']]}
     headers={'Content-Type':'application/json'}
     key=os.environ.get('STUDIO_GATEWAY_KEY')
     if key:headers['Authorization']='Bearer '+key
     url=os.environ['STUDIO_GATEWAY_URL'];check(urlsplit(url).scheme in ('http','https'),'生成服务地址必须是 HTTP(S)')
     try:
      with urllib.request.urlopen(urllib.request.Request(url,json.dumps(req,ensure_ascii=False).encode(),headers),timeout=180) as res:
       data=res.read(24*1024*1024+1);check(len(data)<=24*1024*1024,'生成结果超过24MiB传输预算');value=json.loads(data)['artifact']
     except Problem:raise
     except Exception as e:raise Problem('provider_failed',f'生成服务失败（{type(e).__name__}）。检查服务端日志及网关协议。') from None
    validate(task['stage'],value,p)
    if task['stage']=='video':
     for f in value['files']:f.update(self.save_media(f['mimeType'],f.pop('dataBase64')))
     if task['shotId']:
      check(len(value['files'])==1 and value['files'][0]['shotId']==task['shotId'],'网关返回了其他镜头，拒绝局部重做结果')
      artifact=p['artifacts'].get('video',{});old=[] if artifact.get('stale') else artifact.get('value',{}).get('files',[])
      value['files']=[f for f in old if f['shotId']!=task['shotId']]+value['files']
   with self.lock:
    saved=self.get('task',tid)
    if saved['status']=='cancelled':return
    task={**saved,**({'generation':task['generation']} if 'generation' in task else {})}
    current=self.get('project',task['projectId'])
    if not self.inputs_current(task,current) or (task.get('automationId') and not self.automation.accepts(task,current)):task.update(status='stale',result=value,error='输入在任务运行期间已更新；结果保留，但不会覆盖当前项目。')
    elif task['stage']=='assemble':
     old=current['artifacts'].get('assemble')
     if old:current['history'].append({'stage':'assemble',**old})
     current['revision']+=1;current['artifacts']['assemble']={'value':value,'approved':True,'stale':False,'revision':current['revision'],'source':tid};self.put('project',current['id'],current);task.update(status='succeeded',result=value)
     if task.get('automationId'):self.automation.applied(task,current)
    else:task.update(status='awaiting_approval',result=value)
    self.put('task',tid,task)
  except Exception as e:
   with self.lock:
    task=self.get('task',tid)
    if task['status']!='cancelled':
     task.update(status='failed',error=e.message if isinstance(e,Problem) else f'本地处理失败（{type(e).__name__}）')
     if task.get('generation',{}).get('provider') in ('gradio-zimage','comfy-minimax','qwen-masked-edit','comfy-qwen-reference'):
      task['generation']['finishReason']='local_failure'
      for run in task['generation']['runs']:
       if run['status'] not in ('completed','remote_completed','verification_failed'):run.setdefault('remoteOutcome','unknown')
     self.put('task',tid,task)
  finally:self.automation.task_finished(tid)
 def approve(self,tid,automation_id=None):
  with self.lock:
   t=self.get('task',tid);check(t['status']=='awaiting_approval','任务不处于待审批状态','invalid_state',409)
   active=self.automation.active(t['projectId']);check(not active or active['id']==automation_id,'自动流程会应用此结果；请先停止流程再手动审批','automation_active',409)
   p=self.get('project',t['projectId']);check(self.inputs_current(t,p),'任务所用输入已更新，不能应用旧结果','revision_conflict',409)
   self.artifact(t['projectId'],t['stage'],t['result'],None,tid);t['status']='succeeded'
   if automation_id:t['approval']={'mode':'automatic','automationId':automation_id,'at':time.time()}
   self.put('task',tid,t);return t
 def cancel(self,tid):
  with self.lock:
   t=self.get('task',tid);check(t['status'] in ('queued','running','awaiting_approval'),'当前任务不可取消','invalid_state',409)
   t.update(status='cancelled',error='本地停止接纳结果；正在运行的远端任务可能继续执行。');self.put('task',tid,t);self.automation.task_finished(tid);return t
 def media_progress(self,tid,value,meta):
  with self.lock:
   t=self.get('task',tid)
   t['result']=copy.deepcopy(value);t['generation']=copy.deepcopy(meta);self.put('task',tid,t)
 def save_media(self,mime,data):
  check(mime in MEDIA_TYPES and isinstance(data,str),'仅支持PNG、JPEG、WebP、MP4');check(len(data)<=22*1024*1024,'素材超过本地传输预算')
  try:raw=base64.b64decode(data,validate=True)
  except Exception:raise Problem('invalid_media','素材不是有效base64') from None
  return self.save_media_bytes(raw,mime)
 def save_media_bytes(self,raw,mime=None,expected_dimensions=None):
  facts=inspect_media(raw,mime)
  if expected_dimensions is not None:check(facts['kind']=='image' and (facts.get('width'),facts.get('height'))==expected_dimensions,'图片格式或尺寸不匹配','image_dimensions_mismatch')
  rel='media/'+ident()+MEDIA_TYPES[facts['mimeType']][0];(self.directory/rel).write_bytes(raw)
  return {'path':rel,**facts}
 def assembly_media(self,p,source):
  check(source in ('video','storyboard_images'),'合成素材来源无效')
  value=p['artifacts'].get(source);check(value and value['approved'] and not value['stale'],'所选合成素材尚未完成审批或已过期','prerequisite_missing',409)
  return {f['shotId']:f for f in value['value']['files']}
 def assemble(self,task,p):
  self.dependencies(p,'assemble');shots=p['artifacts']['storyboard']['value']['shots'];source=task.get('options',{}).get('mediaSource','video');files=self.assembly_media(p,source);keep_audio=task.get('options',{}).get('keepAudio',False)
  check(all(s['id'] in files for s in shots),'仍有镜头缺少素材','media_missing',409)
  ratio=p['artifacts'].get('direction',{}).get('value',{}).get('ratio','16:9');width,height=(720,1280) if ratio=='9:16' else (1280,720)
  with tempfile.TemporaryDirectory(prefix='render-',dir=self.directory) as tmp:
   clips=[]
   for i,s in enumerate(shots):
    if self.cancelled(task['id']):raise Problem('cancelled','合成已取消')
    f=files[s['id']];path=(self.directory/f['path']).resolve();check(path.is_relative_to((self.directory/'media').resolve()) and path.is_file(),'素材路径无效')
    clip=Path(tmp)/f'{i:04d}.mp4';args=['ffmpeg','-nostdin','-v','error','-y']
    args+=['-loop','1'] if f['kind']=='image' else ['-stream_loop','-1']
    args+=['-i',str(path)]
    audio=[]
    if keep_audio:
     probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type','-of','json',str(path)],timeout=30));has_audio=any(stream.get('codec_type')=='audio' for stream in probe.get('streams',[]))
     if not has_audio:args+=['-f','lavfi','-i','anullsrc=channel_layout=stereo:sample_rate=48000']
     audio=['-map','0:v:0','-map','0:a:0' if has_audio else '1:a:0','-af','aresample=48000:async=1:first_pts=0,apad','-ac','2','-c:a','aac','-b:a','128k']
    else:audio=['-an']
    args+=['-t',str(s['duration']),'-vf',f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1','-r','24',*audio,'-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p',str(clip)]
    subprocess.run(args,check=True,timeout=120,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE);clips.append(clip)
   listing=Path(tmp)/'clips.txt';listing.write_text('\n'.join(f"file '{c.name}'" for c in clips))
   rel='media/'+ident()+'.mp4';subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-f','concat','-safe','1','-i',str(listing),'-c','copy','-movflags','+faststart',str(self.directory/rel)],check=True,timeout=120,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
  return {'path':rel,'duration':sum(s['duration'] for s in shots),'sourceStage':source,'audioPreserved':keep_audio,'note':('分镜图片静音粗剪（静帧，不是AI视频）' if source=='storyboard_images' else ('镜头素材粗剪，保留原音轨（无音轨镜头补静音）' if keep_audio else '镜头素材静音粗剪'))+'；独立对白、配乐混音尚未接入。'}
 def agent(self,aid,value):
  with self.lock:
   a=self.get('agent',aid)
   for k in ('name','prompt','model'):
    if k in value:check(isinstance(value[k],str) and len(value[k])<=10000,'Agent配置格式错误');a[k]=value[k]
   if 'enabled' in value:check(type(value['enabled']) is bool,'enabled必须为布尔值');a['enabled']=value['enabled']
   if 'skills' in value:check(isinstance(value['skills'],list) and all(isinstance(x,str) for x in value['skills']),'skills必须是字符串列表');a['skills']=value['skills']
   self.put('agent',aid,a);return a

class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def send_json(self,value,status=200):
  data=json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode();compressed='gzip' in self.headers.get('Accept-Encoding','') and len(data)>1024
  if compressed:data=gzip.compress(data,compresslevel=1)
  self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Vary','Accept-Encoding')
  if compressed:self.send_header('Content-Encoding','gzip')
  self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
 def send_media(self,s,path):
  file=(s.directory/path.lstrip('/')).resolve();check(file.is_relative_to((s.directory/'media').resolve()) and file.is_file(),'素材不存在',status=404)
  with file.open('rb') as stream:
   size=os.fstat(stream.fileno()).st_size;start=0;end=size-1;range_header=self.headers.get('Range');partial=bool(range_header)
   if range_header:
    match=re.fullmatch(r'bytes=(\d*)-(\d*)',range_header)
    if not match or not any(match.groups()):return self.range_error(size)
    first,last=match.groups()
    if first:start=int(first);end=min(int(last) if last else size-1,size-1)
    else:start=max(0,size-int(last))
    if start>=size or end<start:return self.range_error(size)
   self.send_response(206 if partial else 200);self.send_header('Content-Type',{'.png':'image/png','.jpg':'image/jpeg','.webp':'image/webp','.mp4':'video/mp4'}.get(file.suffix,'application/octet-stream'));self.send_header('Accept-Ranges','bytes');self.send_header('Cache-Control','private, max-age=31536000, immutable')
   if partial:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
   remaining=end-start+1;self.send_header('Content-Length',str(remaining));self.end_headers();stream.seek(start)
   try:
    while remaining:
     chunk=stream.read(min(65536,remaining))
     if not chunk:break
     self.wfile.write(chunk);remaining-=len(chunk)
   except (BrokenPipeError,ConnectionResetError):pass
 def range_error(self,size):
  self.send_response(416);self.send_header('Content-Range',f'bytes */{size}');self.send_header('Content-Length','0');self.end_headers()
 def body(self):
  size=int(self.headers.get('Content-Length','0'));check(0<size<=24*1024*1024,'请求大小无效',status=413)
  try:v=json.loads(self.rfile.read(size))
  except Exception:raise Problem('invalid_json','请求不是有效JSON') from None
  check(isinstance(v,dict),'请求必须是JSON对象');return v
 def route(self):
  host=self.headers.get('Host','');check(host in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'),'Host无效',status=403)
  if self.command!='GET':
   origin=self.headers.get('Origin');check(not origin or origin in (f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}'),'只接受本地同源写入',status=403)
   check(self.headers.get('Content-Type','').split(';')[0]=='application/json','写入需要application/json',status=415)
  parts=urlsplit(self.path).path.strip('/').split('/');s=self.server.studio
  if parts[0]!='api':
   path=urlsplit(self.path).path
   if path.startswith('/media/'):return self.send_media(s,path)
   name='index.html' if path=='/' else path.lstrip('/');check(name in self.server.assets,'文件不存在',status=404)
   data,etag=self.server.assets[name]
   self.send_response(304 if self.headers.get('If-None-Match')==etag else 200);self.send_header('ETag',etag);self.send_header('Cache-Control','no-cache');self.send_header('Content-Type',STATIC_TYPES[name])
   if self.headers.get('If-None-Match')==etag:self.end_headers();return
   self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data);return
  route=parts[1:];method=self.command
  if route==['state'] and method=='GET':return self.send_json(s.snapshot(parse_qs(urlsplit(self.path).query).get('view',['full'])[0]))
  if len(route)==2 and route[0]=='automations' and method=='GET':return self.send_json(s.get('automation',route[1]))
  if len(route)==2 and route[0] in ('tasks','projects') and method=='GET':return self.send_json(s.get('task' if route[0]=='tasks' else 'project',route[1]))
  b={} if method=='GET' else self.body()
  if len(route)==3 and route[0]=='projects' and route[2]=='references' and method=='POST':return self.send_json(s.references(route[1],b))
  if len(route)==3 and route[0]=='projects' and route[2]=='automation' and method=='POST':return self.send_json(s.automation.start(route[1],b),202)
  if len(route)==3 and route[0]=='automations' and route[2]=='stop' and method=='POST':return self.send_json(s.automation.stop(route[1]))
  if route==['projects'] and method=='POST':return self.send_json(s.project(b.get('title'),b.get('brief','')),201)
  if len(route)==3 and route[0]=='projects' and route[2]=='import-script' and method=='POST':
   text=b.get('text');check(isinstance(text,str) and 0<len(text.strip())<=100000,'剧本为空或超过10万字')
   sections=re.split(r'(?m)^(第[0-9一二三四五六七八九十百]+集[^\n]*)$',text.strip())
   episodes=[]
   if sections[0].strip():episodes.append({'title':'第1集' if len(sections)==1 else '序章','text':sections[0].strip()})
   for i in range(1,len(sections),2):
    check(bool(sections[i+1].strip()),'存在空的分集剧本');episodes.append({'title':sections[i].strip(),'text':sections[i+1].strip()})
   return self.send_json(s.artifact(route[1],'script',{'episodes':episodes},b.get('revision'),source='script-import'))
  if len(route)==3 and route[0]=='projects' and route[2]=='apply-phase-proposal' and method=='POST':return self.send_json(s.apply_phase_proposal(route[1],b.get('proposalId'),b.get('revision')))
  if len(route)==3 and route[0]=='projects' and route[2]=='artifact' and method=='POST':return self.send_json(s.artifact(route[1],b.get('stage'),b.get('value'),b.get('revision')))
  if len(route)==3 and route[0]=='projects' and route[2]=='tasks' and method=='POST':return self.send_json(s.enqueue(route[1],b.get('stage'),b.get('instruction',''),b.get('shotId'),b.get('options'),b.get('itemId')),202)
  if len(route)==3 and route[0]=='projects' and route[2]=='messages' and method=='POST':
   with s.lock:
    p=s.get('project',route[1]);aid=b.get('agentId');s.get('agent',aid);text=b.get('text');check(isinstance(text,str) and 0<len(text)<=10000,'消息为空或过长');p['messages'].append({'id':ident(),'agentId':aid,'text':text,'at':time.time(),'role':'human'});s.put('project',p['id'],p);s.invalidate_pending(p);return self.send_json(p)
  if len(route)==2 and route[0]=='agents' and method=='POST':return self.send_json(s.agent(route[1],b))
  if len(route)==3 and route[0]=='tasks' and method=='POST':
   if route[2]=='approve':return self.send_json(s.approve(route[1]))
   if route[2]=='cancel':return self.send_json(s.cancel(route[1]))
  if route==['media'] and method=='POST':return self.send_json(s.save_media(b.get('mimeType'),b.get('dataBase64')),201)
  raise Problem('not_found','接口不存在',404)
 def do_GET(self):self.handle_request()
 def do_POST(self):self.handle_request()
 def handle_request(self):
  try:self.route()
  except (BrokenPipeError, ConnectionResetError):return
  except Problem as e:self.send_json({'error':{'code':e.code,'message':e.message,**({'details':e.details} if e.details else {})}},e.status)
  except (ValueError,TypeError,KeyError):self.send_json({'error':{'code':'invalid_input','message':'请求字段格式错误'}},400)
  except Exception:self.send_json({'error':{'code':'internal_error','message':'本地服务处理失败'}},500)

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=4173);parser.add_argument('--data-dir',default=os.environ.get('STUDIO_DATA_DIR',str(Path(os.environ.get('XDG_DATA_HOME',str(Path.home()/'.local'/'share')))/'pocket-video-craft')));parser.add_argument('--vllm-url',default=os.environ.get('STUDIO_VLLM_URL'));parser.add_argument('--vllm-model',default=os.environ.get('STUDIO_VLLM_MODEL'));parser.add_argument('--image-url',default=os.environ.get('STUDIO_IMAGE_URL'));parser.add_argument('--edit-url',default=os.environ.get('STUDIO_EDIT_URL'));parser.add_argument('--comfy-url',default=os.environ.get('STUDIO_COMFY_URL'));args=parser.parse_args()
 vllm=VllmAdapter(args.vllm_url,args.vllm_model) if args.vllm_url else None
 if vllm:
  try:vllm.discover()
  except Problem as e:vllm.unavailable_reason=e.message;print('Text service unavailable: '+e.message,flush=True)
 image=ZImageAdapter(args.image_url) if args.image_url else None
 if image:
  try:image.discover()
  except Problem as e:image.unavailable_reason=e.message;print('Image service unavailable: '+e.message,flush=True)
 video=ComfyAdapter(args.comfy_url) if args.comfy_url else None
 if video:
  try:video.discover()
  except Problem as e:video.unavailable_reason=e.message;print('ComfyUI unavailable: '+e.message,flush=True)
 image_edit=QwenEditAdapter(args.edit_url) if args.edit_url else None
 if image_edit:
  try:image_edit.discover()
  except Problem as e:image_edit.unavailable_reason=e.message;print('Image edit unavailable: '+e.message,flush=True)
 studio=Studio(args.data_dir,vllm=vllm,image=image,video=video,image_edit=image_edit);server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler);server.studio=studio
 print(f'Local studio: http://127.0.0.1:{args.port} | text: {vllm.model if vllm else 'not configured'} | image: {image.base_url if image else 'not configured'} | media gateway: {bool(os.environ.get("STUDIO_GATEWAY_URL"))}',flush=True)
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:server.server_close();studio.pool.shutdown(wait=True);studio.db.close()
if __name__=='__main__':main()
