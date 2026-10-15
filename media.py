"""Own byte-format identification for uploaded and provider-returned media."""
import hashlib, struct
from errors import check, Problem
MEDIA_TYPES={'image/png':('.png','image'),'image/jpeg':('.jpg','image'),'image/webp':('.webp','image'),'video/mp4':('.mp4','video')}
MAX_MEDIA_BYTES=16*1024*1024

def inspect_media(raw, mime=None):
 check(isinstance(raw,bytes) and 0<len(raw)<=MAX_MEDIA_BYTES,'素材为空或超过16MiB预算','invalid_media')
 if len(raw)>=24 and raw.startswith(b'\x89PNG\r\n\x1a\n') and raw[12:16]==b'IHDR':
  detected='image/png';width,height=struct.unpack('>II',raw[16:24])
 elif len(raw)>=30 and raw[:4]==b'RIFF' and raw[8:12]==b'WEBP':
  detected='image/webp';kind=raw[12:16]
  check(int.from_bytes(raw[4:8],'little')+8==len(raw),'WebP长度与字节不符','invalid_media')
  if kind==b'VP8X':width=1+int.from_bytes(raw[24:27],'little');height=1+int.from_bytes(raw[27:30],'little')
  elif kind==b'VP8 ':
   check(raw[23:26]==b'\x9d\x01\x2a','WebP帧头无效','invalid_media');width=int.from_bytes(raw[26:28],'little')&0x3fff;height=int.from_bytes(raw[28:30],'little')&0x3fff
  elif kind==b'VP8L':
   check(raw[20]==0x2f,'WebP无损帧头无效','invalid_media');bits=int.from_bytes(raw[21:25],'little');width=1+(bits&0x3fff);height=1+((bits>>14)&0x3fff)
  else:raise Problem('invalid_media','不支持的WebP图像头')
 elif raw.startswith(b'\xff\xd8\xff'):
  detected='image/jpeg';width=height=None
 elif len(raw)>12 and raw[4:8]==b'ftyp':
  detected='video/mp4';width=height=None
 else:raise Problem('invalid_media','素材不是可识别的PNG、JPEG、WebP或MP4')
 check(mime is None or mime==detected,'素材字节与声明类型不匹配','invalid_media')
 if width is not None:check(0<width<=8192 and 0<height<=8192 and width*height<=16777216,'图片尺寸超过本地解码预算','invalid_media')
 return {'mimeType':detected,'kind':MEDIA_TYPES[detected][1],'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),**({'width':width,'height':height} if width is not None else {})}
