"""Artifact contracts and local semantic validation, shared by providers."""
import math
from errors import check
from media import MEDIA_TYPES
from references import stamp as reference_stamp

IMAGE_STAGES={'character_images':('characters','characters','assetId'),'scene_images':('scenes','scenes','assetId'),'storyboard_images':('storyboard','shots','shotId')}

SCHEMAS = {
 'direction': {'style':'string','ratio':'16:9 or 9:16','notes':'string'},
 'script': {'episodes':[{'title':'string','text':'string'}]},
 'characters': {'characters':[{'id':'string','name':'string','description':'stable appearance only','visual':True,'subjectCount':1,'states':[{'id':'state-id','name':'stage name','description':'appearance in this stage only'}]}]},
 'scenes': {'scenes':[{'id':'string','name':'string','description':'string'}]},
 'storyboard': {'shots':[{'id':'string','episode':1,'description':'motion over the shot','frameDescription':'one visible instant for the still image','dialogue':'string','duration':5,'characterIds':['character-id'],'sceneId':'scene-id'}]},
 'character_images':{'files':[{'assetId':'character-id','path':'local media path'}]},
 'scene_images':{'files':[{'assetId':'scene-id','path':'local media path'}]},
 'storyboard_images':{'files':[{'shotId':'shot-id','path':'local media path'}]},
 'video': {'files':[{'shotId':'shot-id','kind':'image or video','mimeType':'image/png or video/mp4','dataBase64':'actual generated media bytes'}]},
 'sound': {'notes':'global music and voice style only','cues':[{'shotId':'shot-id','description':'audio for this shot only'}]},
}
def validate(stage, value, project):
 check(isinstance(value,dict),'产物必须是 JSON 对象')
 if stage == 'direction':
  check(value.get('ratio') in ('16:9','9:16'),'画幅仅支持16:9 / 9:16'); check(isinstance(value.get('style'),str),'缺少style')
 elif stage in ('script','characters','scenes'):
  key={'script':'episodes','characters':'characters','scenes':'scenes'}[stage]; rows=value.get(key)
  check(isinstance(rows,list) and len(rows)<=500,'列表格式错误或超过本地资源预算500项')
  if stage=='script': check(bool(rows),'剧本不能为空')
  keys=['title','text'] if stage=='script' else ['id','name','description']
  check(all(isinstance(r,dict) and all(isinstance(r.get(k),str) and r[k].strip() for k in keys) for r in rows),'产物字段为空或类型错误')
  if stage=='script':check(sum(len(r['text']) for r in rows)<=100000,'剧本文字超过10万字')
  else:check(len({r['id'] for r in rows})==len(rows),'资产ID重复')
  if stage=='characters':
   for row in rows:
    check(type(row.get('visual',True)) is bool,'角色是否出镜须为布尔值')
    check(type(row.get('subjectCount',1)) is int and 1<=row.get('subjectCount',1)<=20,'角色主体数量需为1至20')
    states=row.get('states',[]);check(isinstance(states,list) and len(states)<=20,'角色阶段需为最多20项的列表')
    check(all(isinstance(s,dict) and all(isinstance(s.get(k),str) and s[k].strip() for k in ('id','name','description')) for s in states),'角色阶段字段无效')
    check(len({s['id'] for s in states})==len(states),'同一角色的阶段ID重复')
 elif stage=='storyboard':
  rows=value.get('shots');check(isinstance(rows,list) and 0<len(rows)<=200,'需要1至200个分镜（本地资源预算）')
  episodes=project['artifacts'].get('script',{}).get('value',{}).get('episodes',[])
  chars={r['id'] for r in project['artifacts'].get('characters',{}).get('value',{}).get('characters',[])}
  scenes={r['id'] for r in project['artifacts'].get('scenes',{}).get('value',{}).get('scenes',[])}
  for r in rows:
   check(isinstance(r,dict) and isinstance(r.get('id'),str) and r['id'].strip(),'分镜缺少id')
   check(isinstance(r.get('description'),str) and r['description'].strip(),'分镜缺少描述')
   check(isinstance(r.get('dialogue',''),str),'对白必须是字符串')
   if 'frameDescription' in r:check(isinstance(r['frameDescription'],str) and r['frameDescription'].strip(),'首帧画面必须是非空字符串')
   check(type(r.get('episode')) is int and 1<=r['episode']<=len(episodes),'分镜集数无效')
   d=r.get('duration');check(type(d) in (int,float) and math.isfinite(d) and 0<d<=60,'镜头时长必须为0至60秒')
   check(isinstance(r.get('characterIds',[]),list) and all(isinstance(c,str) and c in chars for c in r.get('characterIds',[])),'角色引用不存在')
   character_profiles(project,r)
   check(not r.get('sceneId') or r['sceneId'] in scenes,'场景引用不存在')
  check(len({r['id'] for r in rows})==len(rows),'分镜ID重复')
  check(sum(r['duration'] for r in rows)<=600,'总时长超过本地粗剪预算10分钟')
 elif stage in ('video','character_images','scene_images','storyboard_images'):
  source,key,identity=('storyboard','shots','shotId') if stage=='video' else IMAGE_STAGES[stage]
  ids={r['id'] for r in project['artifacts'].get(source,{}).get('value',{}).get(key,[])}
  rows=value.get('files');check(isinstance(rows,list) and bool(rows),'媒体素材为空')
  for r in rows:
   check(isinstance(r,dict) and isinstance(r.get(identity),str) and r[identity] in ids and r.get('mimeType') in MEDIA_TYPES,'素材身份或类型无效')
   if stage!='video':check(MEDIA_TYPES[r['mimeType']][1]=='image','图片阶段不接受视频')
   if stage=='character_images':
    char=next(c for c in project['artifacts']['characters']['value']['characters'] if c['id']==r['assetId']);check(char.get('visual',True),'仅声音角色不接受角色图片');states={s['id'] for s in char.get('states',[])}
    check(r.get('stateId') in states if states else not r.get('stateId'),'角色图片的阶段引用不存在或未指定')
  check(len({(r[identity],r.get('stateId') if stage=='character_images' else None) for r in rows})==len(rows),'同一资产与阶段存在重复素材')
 elif stage=='sound':
  check(isinstance(value.get('notes'),str),'声音方案缺少notes');cues=value.get('cues',[]);check(isinstance(cues,list) and len(cues)<=200,'声音镜头方案列表无效')
  ids={s['id'] for s in project['artifacts'].get('storyboard',{}).get('value',{}).get('shots',[])}
  check(all(isinstance(c,dict) and c.get('shotId') in ids and isinstance(c.get('description'),str) and c['description'].strip() for c in cues),'声音镜头引用或描述无效')
  check(len({c['shotId'] for c in cues})==len(cues),'声音镜头方案重复')
 return value

def character_appearance(char, state_id=None):
 states={s['id']:s for s in char.get('states',[])}
 if states:
  check(state_id in states,'未选择 '+char['name']+' 的有效阶段','character_state_missing');state=states[state_id]
  description=char['description']+'。当前阶段：'+state['name']+'。'+state['description']
 else:check(not state_id,'该角色没有此阶段');description=char['description']
 if char.get('subjectCount',1)>1:description+='。主体数量：'+str(char['subjectCount'])
 return {'id':char['id'],'name':char['name'],'description':description,'stateId':state_id}

def character_profiles(project, shot):
 """Resolve one exact appearance per referenced character, shared by media providers."""
 chars={c['id']:c for c in project['artifacts'].get('characters',{}).get('value',{}).get('characters',[])}
 selected=shot.get('characterStates',{});ids=shot.get('characterIds',[])
 check(isinstance(selected,dict) and set(selected)<=set(ids),'镜头角色阶段只能引用本镜头角色')
 profiles=[]
 for cid in ids:
  check(cid in chars,'角色引用不存在');check(chars[cid].get('visual',True),'仅声音角色不能列入画面角色，请在对白或声音方案中标明说话者');profiles.append(character_appearance(chars[cid],selected.get(cid)))
 return profiles


def json_schema(stage, project):
 """Use the same owning artifact boundary to define provider output shapes."""
 text={'type':'string'}
 def obj(properties):return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}
 def array(item, minimum=0, maximum=500):return {'type':'array','items':item,'minItems':minimum,'maxItems':maximum}
 if stage=='direction':return obj({'style':text,'ratio':{'type':'string','enum':['16:9','9:16']},'notes':text})
 if stage=='script':return obj({'episodes':array(obj({'title':text,'text':text}),1)})
 if stage=='characters':return obj({'characters':array(obj({'id':text,'name':text,'description':text,'visual':{'type':'boolean'},'subjectCount':{'type':'integer','minimum':1,'maximum':20},'states':array(obj({'id':text,'name':text,'description':text}),maximum=20)}))})
 if stage=='scenes':return obj({stage:array(obj({'id':text,'name':text,'description':text}))})
 if stage=='sound':return obj({'notes':text,'cues':array(obj({'shotId':{'type':'string','enum':[s['id'] for s in project['artifacts']['storyboard']['value']['shots']]},'description':text}),maximum=200)})
 check(stage=='storyboard','该阶段不能使用文本模型','unsupported_stage')
 episodes=project['artifacts']['script']['value']['episodes']
 chars=[r['id'] for r in project['artifacts']['characters']['value']['characters'] if r.get('visual',True)]
 scenes=[r['id'] for r in project['artifacts']['scenes']['value']['scenes']]
 references=array({'type':'string','enum':chars}) if chars else array(text,maximum=0)
 states={'type':'object','properties':{c['id']:{'type':'string','enum':[s['id'] for s in c.get('states',[])]} for c in project['artifacts']['characters']['value']['characters'] if c.get('states')},'additionalProperties':False}
 shot=obj({'id':text,'episode':{'type':'integer','minimum':1,'maximum':len(episodes)},'description':text,'frameDescription':text,'dialogue':text,'duration':{'type':'number','exclusiveMinimum':0,'maximum':60},'characterIds':references,'characterStates':states,'sceneId':{'type':'string','enum':['']+scenes}})
 return obj({'shots':array(shot,1,200)})

# Exact artifact inputs consumed by native providers; readiness prerequisites are separate.
TEXT_INPUTS={
 'direction':['direction'],'script':['direction','script'],
 'characters':['direction','script','characters'],'scenes':['direction','script','scenes'],
 'storyboard':['direction','script','characters','scenes','storyboard'],
 'sound':['direction','storyboard','sound'],
}
IMAGE_INPUTS={
 'character_images':['direction','characters','character_images'],
 'scene_images':['direction','scenes','scene_images'],
 'storyboard_images':['direction','storyboard','characters','scenes','storyboard_images'],
}

VIDEO_INPUTS=['direction','storyboard','characters','scenes','storyboard_images','sound','video']

# Consumed artifact inputs also own invalidation; readiness prerequisites stay separate.
PRODUCTION_INPUTS={**TEXT_INPUTS,**IMAGE_INPUTS,'video':VIDEO_INPUTS}

def input_stamp(project, keys, agent_id=None, all_messages=False):
 messages=project['messages'] if all_messages else [m for m in project['messages'] if m.get('agentId')==agent_id] if agent_id else []
 refs=reference_stamp(project)
 return {'project':{'title':project['title'],'brief':project['brief']},**({'references':refs} if refs else {}),'artifacts':{k:{field:project['artifacts'][k].get(field) for field in ('revision','stale','approved')} if k in project['artifacts'] else None for k in keys},'messages':[m['id'] for m in messages[-20:]]}
