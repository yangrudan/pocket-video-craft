"""Shared same-origin ComfyUI transport; provider graphs stay in their adapters."""
import json,socket,threading,urllib.error,urllib.request,uuid
from urllib.parse import urlsplit
from errors import Problem,check

class ComfyTransport:
 def __init__(self,url):
  p=urlsplit(url);check(p.scheme in ('http','https') and p.hostname and not p.username and not p.password and not p.query and not p.fragment,'ComfyUI URL无效')
  self.base_url=url.rstrip('/');self.origin=(p.scheme,p.netloc);self.lock=threading.Lock();self.available=False;self.unavailable_reason=None
 def open(self,path,payload=None,headers=None):
  request=urllib.request.Request(self.base_url+path,payload if isinstance(payload,bytes) else None if payload is None else json.dumps(payload,ensure_ascii=False).encode(),headers or {'Content-Type':'application/json'})
  origin=self.origin
  class Redirect(urllib.request.HTTPRedirectHandler):
   def redirect_request(self,req,fp,code,msg,h,url):
    check((urlsplit(url).scheme,urlsplit(url).netloc)==origin,'ComfyUI重定向离开选定服务','provider_origin_mismatch')
    return super().redirect_request(req,fp,code,msg,h,url)
  try:return urllib.request.build_opener(Redirect()).open(request,timeout=30)
  except urllib.error.HTTPError as e:
   detail=e.read(4096).decode('utf-8',errors='replace');raise Problem('comfy_http_error',f'ComfyUI HTTP {e.code}: {detail}',502) from None
  except (TimeoutError,socket.timeout,urllib.error.URLError):raise Problem('comfy_unreachable','ComfyUI请求超时或无法连接；提交结果可能未知，不会自动重放。',502) from None
 def json(self,path,payload=None):
  with self.open(path,payload) as r:raw=r.read(8*1024*1024+1)
  check(len(raw)<=8*1024*1024,'ComfyUI JSON超过8MiB预算')
  try:value=json.loads(raw)
  except ValueError:raise Problem('comfy_response','ComfyUI返回无效JSON',502) from None
  check(isinstance(value,dict),'ComfyUI返回的JSON不是对象','comfy_response')
  return value
 def upload(self,raw,facts,task_id,name):
  boundary='studio'+uuid.uuid4().hex;filename=task_id+'_'+name+{'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp'}[facts['mimeType']]
  head=f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{filename}"\r\nContent-Type: {facts["mimeType"]}\r\n\r\n'.encode()
  body=head+raw+f'\r\n--{boundary}--\r\n'.encode()
  with self.open('/upload/image',body,{'Content-Type':'multipart/form-data; boundary='+boundary}) as r:data=r.read(65537)
  check(len(data)<=65536,'图片上传响应过大')
  try:v=json.loads(data)
  except ValueError:raise Problem('comfy_response','ComfyUI图片上传返回无效JSON',502) from None
  check(isinstance(v,dict) and isinstance(v.get('name'),str) and v.get('type')=='input','ComfyUI图片上传响应无效')
  return v.get('subfolder','').rstrip('/')+'/'+v['name'] if v.get('subfolder') else v['name']
