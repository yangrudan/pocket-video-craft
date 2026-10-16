"""Shared image parameters and prompt planning, independent of transport."""
from errors import check
from artifacts import IMAGE_STAGES,character_profiles,character_appearance

def image_options(value,project,stage):
 check(isinstance(value,dict),'图片参数必须是对象')
 check(set(value)<= ({'width','height','steps','seed','stateId','promptMode'} if stage=='character_images' else {'width','height','steps','seed','promptMode'}),'未知图片参数')
 check(value.get('promptMode','append') in ('append','replace'),'图片提示词模式无效')
 check('stateId' not in value or isinstance(value['stateId'],str) and value['stateId'],'角色阶段选择无效')
 ratio=project['artifacts'].get('direction',{}).get('value',{}).get('ratio','16:9')
 default=(576,1024) if ratio=='9:16' else ((1024,1024) if stage=='character_images' else (1024,576))
 result={'width':default[0],'height':default[1],'steps':9,'seed':42,**value}
 for k in ('width','height'):check(type(result[k]) is int and 256<=result[k]<=2048 and result[k]%32==0,'图片尺寸需为256至2048之间的32倍数（本地资源配置）')
 check(result['width']*result['height']<=2097152,'单图超过2M像素生成预算');check(type(result['steps']) is int and 1<=result['steps']<=50,'步数需为1至50');check(type(result['seed']) is int and 0<=result['seed']<=2**32-1,'种子需为0至2^32-1整数')
 return result

def plan_images(task,project):
 stage=task['stage'];source,key,identity=IMAGE_STAGES[stage];rows=project['artifacts'][source]['value'][key]
 chosen=task.get('itemId') or task.get('shotId')
 if task['options'].get('promptMode')=='replace':check(chosen and task['instruction'].strip(),'替换提示词需选择单张图片并输入完整画面描述')
 if chosen:rows=[r for r in rows if r['id']==chosen];check(len(rows)==1,'所选图片资产不存在')
 if stage=='character_images':
  rows=[r for r in rows if r.get('visual',True)]
  if chosen:check(bool(rows),'仅声音角色不生成形象','voice_only_character')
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
   scene=scenes.get(row.get('sceneId'),{});prompt=f"单一连续画面的电影静帧，一个镜头一张图，不是分格漫画、拼图或分镜表。首帧这一瞬间：{row.get('frameDescription',row['description'])}。角色外观：{profiles}。环境：{scene.get('description','')}。"
  if task['options'].get('promptMode')=='replace':prompt=task['instruction']+'。'
  prompt+=f"统一视觉风格：{style}。无字幕、无水印。{task['instruction'] if task['options'].get('promptMode')!='replace' else ''}"
  prompt+='\n当前任务只输出一张完整画面，充满画幅；不要上下分格、拼图、对照图或重复主体。'
  if stage=='scene_images' or stage=='storyboard_images' and not row.get('characterIds'):prompt+='\n当前画面没有任何角色：只绘制环境和道具，不画人物、动物、人形、剪影、人物照片或屏幕中的人像。项目总体要求中的角色外观不适用于当前空场景。'
  params={**{k:v for k,v in task['options'].items() if k not in ('stateId','promptMode')},'seed':(task['options']['seed']+i)%(2**32)}
  result.append({'id':row['id'],'identity':identity,'prompt':prompt,'parameters':params,**({k:row[k] for k in ('stateId','stateName')} if row.get('stateId') else {})})
 return result
