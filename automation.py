"""Persistent serial orchestration over existing production tasks and approvals."""
import shutil, time, uuid
from artifacts import input_stamp, IMAGE_STAGES
from references import check_bindings,enabled as has_references
from errors import Problem, check

ORDER = ('direction','script','characters','scenes','storyboard','character_images','scene_images','storyboard_images','sound','video','assemble')

def public_run(run):
 return {k:v for k,v in run.items() if k not in ('expectedContext','agents','taskIds','instruction')} | {'taskCount':len(run['taskIds'])}

class Automation:
 def __init__(self, studio):
  self.studio=studio
  for run in studio.list('automation'):
   if run['status']=='running':
    run.update(status='interrupted',error='服务重启，自动流程已停止；请检查远端任务后重新点击，已应用产物会复用。',finishedAt=time.time())
    studio.put('automation',run['id'],run)
 def active(self, pid):
  return next((r for r in self.studio.list('automation') if r['projectId']==pid and r['status']=='running'),None)
 def context(self, project):
  return input_stamp(project,ORDER,all_messages=True)
 def accepts(self, task, project):
  run=self.studio.get('automation',task['automationId'])
  return run['status']=='running' and run['expectedContext']==self.context(project) and run['agents']==self.studio.list('agent')
 def applied(self, task, project):
  # Assembly applies inside the task executor; account for that owned write.
  run=self.studio.get('automation',task['automationId'])
  run['expectedContext']=self.context(project)
  self.studio.put('automation',run['id'],run)
 def start(self, pid, body):
  s=self.studio
  check(isinstance(body,dict) and set(body)<= {'revision','instruction','mode'},'自动流程参数无效')
  instruction=body.get('instruction','');mode=body.get('mode','full')
  check(isinstance(instruction,str) and len(instruction)<=9000,'创作要求超过9000字')
  check(mode in ('full','storyboard'),'自动流程范围无效')
  with s.lock:
   p=s.get('project',pid)
   check(type(body.get('revision')) is int and body['revision']==p['revision'],'项目已更新，请刷新后重试','revision_conflict',409)
   check(not self.active(pid),'此项目的自动流程已在运行','automation_exists',409)
   check(not any(t['projectId']==pid and t['status'] in ('queued','running','awaiting_approval') for t in s.list('task')),'请先处理此项目正在执行或待审批的任务','task_exists',409)
   check(bool(p['brief'].strip()) or bool(p['artifacts'].get('script')),'请先填写故事创意或导入剧本')
   agents=s.list('agent');check(all(a['enabled'] for a in agents),'请先启用制作 Agent 团队','agent_disabled',409)
   check(s.vllm is not None and getattr(s.vllm,'available',True),'自动流程需要可用的文本模型','provider_unconfigured',409)
   if has_references(p):
    check(s.reference_image is not None and s.reference_image.available,'已启用参考图，需要支持参考图的Qwen图像服务','provider_unconfigured',409)
   else:check(s.image is not None and s.image.api_name is not None,'自动流程需要可用的图片服务','provider_unconfigured',409)
   if mode=='full':
    check(s.video is not None and s.video.available,'自动成片需要可用的视频服务','provider_unconfigured',409)
    check(shutil.which('ffmpeg') and shutil.which('ffprobe'),'自动成片需要已有 FFmpeg 和 FFprobe','provider_unconfigured',409)
   stages=list(ORDER[:8] if mode=='storyboard' else ORDER)
   run={'id':uuid.uuid4().hex,'projectId':pid,'mode':mode,'instruction':instruction,'status':'running','createdAt':time.time(),'index':0,'steps':[{'stage':k,'status':'pending','completedTasks':0} for k in stages],'taskIds':[],'taskId':None,'error':None,'expectedContext':self.context(p),'agents':agents,'autoApprove':True}
   s.put('automation',run['id'],run);self.advance(run['id']);return public_run(s.get('automation',run['id']))
 def stop(self, rid):
  s=self.studio
  with s.lock:
   run=s.get('automation',rid);check(run['status']=='running','自动流程已经停止','invalid_state',409)
   run.update(status='cancelled',error='已停止自动流程；远端正在生成的任务可能继续执行。',finishedAt=time.time());s.put('automation',rid,run)
   if run['taskId']:
    task=s.get('task',run['taskId'])
    if task['status'] in ('queued','running','awaiting_approval'):s.cancel(task['id'])
   return public_run(run)
 def task_finished(self, tid):
  s=self.studio
  with s.lock:
   task=s.get('task',tid)
   if task.get('automationId'):self.advance(task['automationId'])
 def work(self, stage, p):
  """Return the next missing unit. A fresh partial media artifact is not complete."""
  check_bindings(p,stage)
  artifact=p['artifacts'].get(stage,{})
  fresh=artifact.get('approved') and not artifact.get('stale')
  if stage not in IMAGE_STAGES and stage!='video':return None if fresh else {}
  if stage in IMAGE_STAGES:
   source,key,identity=IMAGE_STAGES[stage];rows=p['artifacts'][source]['value'][key]
   if stage=='character_images':rows=[row for row in rows if row.get('visual',True)]
   desired=[(row['id'],phase['id']) for row in rows for phase in row.get('states',[]) or [{'id':None}]] if stage=='character_images' else [(row['id'],None) for row in rows]
  else:
   identity='shotId';desired=[(row['id'],None) for row in p['artifacts']['storyboard']['value']['shots']]
   check(desired,'分镜没有镜头，请先补充分镜')
  files=artifact.get('value',{}).get('files',[]) if fresh else []
  present={(f.get(identity),f.get('stateId')) for f in files if stage!='video' or f.get('kind')=='video'}
  missing=next((key for key in desired if key not in present),None)
  if missing is None:return None
  item,state=missing
  if stage=='video':return {'shot_id':item,'options':{'frameMode':'storyboard'}}
  return {'item_id':item,'options':{'stateId':state} if state else {}}
 def advance(self, rid):
  s=self.studio
  with s.lock:
   run=s.get('automation',rid)
   if run['status']!='running':return
   try:
    p=s.get('project',run['projectId'])
    check(run['expectedContext']==self.context(p),'项目内容在自动流程中被修改，已停止；请确认修改后重新启动。','automation_inputs_changed',409)
    check(run['agents']==s.list('agent'),'Agent 配置已修改，自动流程已停止；请确认后重新启动。','automation_agents_changed',409)
    if run['taskId']:
     t=s.get('task',run['taskId'])
     if t['status'] in ('queued','running'):return
     check(t['status'] in ('awaiting_approval','succeeded'),t.get('error') or '当前任务未成功完成，自动流程已停止。','automation_task_failed',409)
     if t['status']=='awaiting_approval':s.approve(t['id'],automation_id=rid)
     run['steps'][run['index']]['completedTasks']+=1;run['taskId']=None
     p=s.get('project',run['projectId']);run['expectedContext']=self.context(p)
    while run['index']<len(run['steps']):
     step=run['steps'][run['index']];stage=step['stage'];kwargs=self.work(stage,p)
     if kwargs is None:
      step['status']='succeeded' if step['completedTasks'] else 'reused';run['index']+=1;continue
     step['status']='running'
     extra='\n自动初稿：保留用户剧情与角色要求；分镜的每个镜头时长不超过15秒。' if stage in ('script','storyboard') else ''
     if stage=='assemble':kwargs={'options':{'mediaSource':'video','keepAudio':True}}
     instruction='' if stage in IMAGE_STAGES or stage=='video' else run['instruction']+extra
     t=s.enqueue(run['projectId'],stage,instruction,automation_id=rid,**kwargs)
     run['taskId']=t['id'];run['taskIds'].append(t['id']);s.put('automation',rid,run);return
    run.update(status='succeeded',finishedAt=time.time())
    s.put('automation',rid,run)
   except Exception as error:
    run.update(status='failed',error=error.message if isinstance(error,Problem) else f'自动流程处理失败（{type(error).__name__}），请检查任务后重试。',finishedAt=time.time())
    if run['index']<len(run['steps']):run['steps'][run['index']]['status']='failed'
    s.put('automation',rid,run)
