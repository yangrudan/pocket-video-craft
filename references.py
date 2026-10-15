"""Own uploaded reference identities, visual input bounds and stage selection."""
import base64,hashlib,io,uuid
from pathlib import Path
from urllib.parse import urlsplit
from errors import check,Problem
from media import inspect_media,MAX_MEDIA_BYTES

MAX_ACTIVE=4
ROLES=('character','scene','style','general')
def stamp(p):return [{k:r.get(k) for k in ('id','path','sha256','role','name','targetName','description','sourceUrl')} for r in p.get('references',[]) if r['enabled']]
def local(directory,ref):
 root=(Path(directory)/'media').resolve();path=(Path(directory)/ref['path']).resolve();check(path.is_relative_to(root) and path.is_file(),'参考图片不存在或不属于本地素材');check(path.stat().st_size<=MAX_MEDIA_BYTES,'参考图超过16MiB');raw=path.read_bytes();facts=inspect_media(raw);check(facts['kind']=='image','参考素材须为图片');check(facts['sha256']==ref['sha256'],'参考图文件内容已改变','reference_changed',409);return raw

def decode(raw):
 try:
  from PIL import Image,ImageOps
 except ImportError:raise Problem('reference_dependency','参考图需要已有的 Pillow',503) from None
 import warnings
 try:
  with warnings.catch_warnings():
   warnings.simplefilter('error',Image.DecompressionBombWarning)
   with Image.open(io.BytesIO(raw)) as image:
    check(0<image.width<=8192 and 0<image.height<=8192 and image.width*image.height<=16777216,'参考图超过8192边长或16M像素预算');image.load();return ImageOps.exif_transpose(image).convert('RGB')
 except Problem:raise
 except Exception:raise Problem('reference_invalid','参考图无法解码或超过图片预算') from None

def validate_rows(rows,p,directory):
 check(isinstance(rows,list) and len(rows)<=20,'项目参考库最多20张图片')
 old={r['id']:r for r in p.get('references',[])};result=[]
 for row in rows:
  check(isinstance(row,dict) and set(row)<= {'id','path','name','role','targetName','description','sourceUrl','enabled'},'参考图字段无效')
  rid=row.get('id');check(rid is None or rid in old,'参考图身份不存在')
  if rid:check(row.get('path')==old[rid]['path'],'不能替换既有参考图的原始文件，请新增参考图')
  path=row.get('path');import re
  check(isinstance(path,str) and re.fullmatch(r'media/[a-f0-9]{32}\.(png|jpg|webp)',path),'参考图须先上传为本地图片')
  candidate={'id':rid or uuid.uuid4().hex,'path':path,'role':row.get('role','general'),'enabled':row.get('enabled',True)}
  check(candidate['role'] in ROLES and type(candidate['enabled']) is bool,'参考图类型或启用状态无效')
  for key,limit in (('name',200),('targetName',200),('description',2000),('sourceUrl',2000)):
   value=row.get(key,'');check(isinstance(value,str) and len(value)<=limit,'参考图说明字段无效');candidate[key]=value.strip()
  check(bool(candidate['name']),'请填写参考图名称')
  if candidate['sourceUrl']:check(urlsplit(candidate['sourceUrl']).scheme in ('http','https') and urlsplit(candidate['sourceUrl']).hostname,'来源须为HTTP(S)网页地址')
  file=(Path(directory)/path).resolve();check(file.is_relative_to((Path(directory)/'media').resolve()) and file.is_file(),'参考图尚未上传');check(file.stat().st_size<=MAX_MEDIA_BYTES,'参考图超过16MiB')
  raw=file.read_bytes();facts=inspect_media(raw);check(facts['kind']=='image','参考素材须为图片')
  if rid:check(old[rid]['sha256']==facts['sha256'],'参考图文件内容已改变','reference_changed',409)
  image=decode(raw);candidate.update({k:v for k,v in facts.items() if k not in ('width','height')},width=image.width,height=image.height)
  result.append(candidate)
 check(len({r['id'] for r in result})==len(result),'参考图身份重复')
 check(sum(r['enabled'] for r in result)<=MAX_ACTIVE,'每次最多启用4张参考图（视觉上下文及显存预算）')
 return result

def select(p,stage,item_id=None,shot_id=None):
 refs=[r for r in p.get('references',[]) if r['enabled']]
 if stage in ('direction','script','storyboard','sound'):return refs
 if stage=='characters':return [r for r in refs if r['role'] in ('character','style','general')]
 if stage=='scenes':return [r for r in refs if r['role'] in ('scene','style','general')]
 if stage not in ('character_images','scene_images','storyboard_images'):return []
 chars=p['artifacts'].get('characters',{}).get('value',{}).get('characters',[]);scenes=p['artifacts'].get('scenes',{}).get('value',{}).get('scenes',[])
 def matches(r,rows):return not r['targetName'] or any(r['targetName'] in (row['id'],row['name']) for row in rows)
 if stage=='character_images':return [r for r in refs if r['role'] in ('style','general') or r['role']=='character' and matches(r,[c for c in chars if not item_id or c['id']==item_id])]
 if stage=='scene_images':return [r for r in refs if r['role'] in ('style','general') or r['role']=='scene' and matches(r,[c for c in scenes if not item_id or c['id']==item_id])]
 shots=p['artifacts'].get('storyboard',{}).get('value',{}).get('shots',[]);shots=[s for s in shots if not (shot_id or item_id) or s['id']==(shot_id or item_id)]
 cids={c for s in shots for c in s.get('characterIds',[])};sids={s.get('sceneId') for s in shots}
 return [r for r in refs if r['role'] in ('style','general') or r['role']=='character' and matches(r,[c for c in chars if c['id'] in cids]) and bool(cids) or r['role']=='scene' and matches(r,[c for c in scenes if c['id'] in sids]) and bool(sids)]

def visual_parts(refs,directory):
 from PIL import Image
 parts=[];evidence=[]
 for ref in refs:
  raw=local(directory,ref);image=decode(raw);original=image.size;image.thumbnail((512,512),Image.Resampling.LANCZOS);out=io.BytesIO();image.save(out,format='JPEG',quality=85);normalized=out.getvalue()
  parts.extend([{'type':'text','text':'参考图 '+ref['id']+'：'+str({k:ref[k] for k in ('name','role','targetName','description')})},{'type':'image_url','image_url':{'url':'data:image/jpeg;base64,'+base64.b64encode(normalized).decode()}}])
  evidence.append({'id':ref['id'],'path':ref['path'],'sha256':ref['sha256'],'originalSize':original,'inputSize':image.size,'inputBytes':len(normalized),'inputSha256':hashlib.sha256(normalized).hexdigest(),'normalization':'EXIF transpose; RGB; max 512px; JPEG quality85'})
 return parts,evidence
