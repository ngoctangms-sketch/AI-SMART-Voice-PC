"""Explicit vocabulary and owner-controlled data. Never stores executable commands."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from smart_tv_web import folded, SITES


@dataclass(frozen=True)
class AppSpec:
    name: str
    aliases: tuple
    products: tuple
    publishers: tuple
    web: str = ''


SPECS = {
    'chatgpt': AppSpec('ChatGPT', ('chatgpt','chat gpt','chat gi pi ti','chat g p t'),
        ('chatgpt',), ('openai',), 'https://chatgpt.com/'),
    'gemini': AppSpec('Gemini', ('gemini','gemi nai','gem nai'), ('gemini',), ('google',), 'https://gemini.google.com/'),
    'cimco': AppSpec('CIMCO', ('cimco','xiem co'), ('cimco',), ('cimco',)),
    'cimco_edit': AppSpec('CIMCO Edit', ('cimco edit','xiem co edit'), ('cimco edit',), ('cimco',)),
    'nx': AppSpec('Siemens NX', ('nx','siemens nx','en ich','en x','no ich','en no ich','thiet ke'), ('nx','siemens nx','unigraphics'), ('siemens','ugs','unigraphics')),
    'vscode': AppSpec('Visual Studio Code', ('visual studio code','visual code','vs code','vi suo code','vi suo co','code','v s code'),
        ('visual studio code',), ('microsoft',)),
    'visualstudio': AppSpec('Visual Studio', ('visual studio','vs ide'), ('microsoft visual studio','visual studio'), ('microsoft',)),
    'chrome': AppSpec('Google Chrome', ('chrome','google chrome'), ('google chrome',), ('google',), 'https://www.google.com/'),
    'edge': AppSpec('Microsoft Edge', ('edge','microsoft edge'), ('microsoft edge',), ('microsoft',)),
    'zalo': AppSpec('Zalo', ('zalo','za lo'), ('zalo',), ('vng','vng online','zalo'), 'https://chat.zalo.me/'),
    'netflix': AppSpec('Netflix', ('netflix',), ('netflix',), ('netflix',), 'https://www.netflix.com'),
    'vtvgo': AppSpec('VTV Go', ('vtv go','vtvgo','v t v go'), ('vtv go','vtvgo'), ('vtv','vietnam television'), 'https://vtvgo.vn'),
    'youtube': AppSpec('YouTube', ('youtube','you tube','yt'), ('youtube',), ('google',), 'https://www.youtube.com'),
    'olm': AppSpec('OLM', ('olm','o l m'), ('olm',), ('olm',), 'https://olm.vn'),
    'vieon': AppSpec('VieON', ('vieon','vie on'), ('vieon',), ('vieon','dat viet'), 'https://vieon.vn'),
    'hbo': AppSpec('HBO / Max', ('hbo','hbo go','hbo max','max'), ('hbo','max'), ('warner','hbo'), 'https://www.hbogo.vn'),
    'fptplay': AppSpec('FPT Play', ('fpt play','fptplay'), ('fpt play',), ('fpt',), 'https://fptplay.vn'),
    'tv360': AppSpec('TV360', ('tv360','tv 360'), ('tv360',), ('viettel',), 'https://tv360.vn'),
    'galaxyplay': AppSpec('Galaxy Play', ('galaxy play',), ('galaxy play',), ('galaxy',), 'https://galaxyplay.vn'),
    'inventor': AppSpec('Autodesk Inventor', ('inventor','autodesk inventor','in ven to'), ('autodesk inventor',), ('autodesk',)),
    'ultraviewer': AppSpec('UltraViewer', ('ultraviewer','un tra view','dieu khien tu xa'), ('ultraviewer',), ('duc fabulous',)),
    'notepadpp': AppSpec('Notepad++', ('notepad++','ghi chu'), ('notepad++',), ('don ho',)),
    'notepad': AppSpec('Notepad', ('notepad','so tay'), ('notepad','windows notepad'), ('microsoft',)),
    'coccoc': AppSpec('Cốc Cốc', ('coc coc',), ('coc coc',), ('coc coc','coccoc')),
    'zing': AppSpec('Zing MP3', ('zing','zing mp3','nhac zing'), ('zing mp3',), ('vng','zing'), 'https://zingmp3.vn/'),
    'vlc': AppSpec('VLC media player', ('vlc','vlc media player','xem phim'), ('vlc media player',), ('videolan',)),
    'acrobat': AppSpec('Adobe Acrobat', ('pdf','a do bi','adobe acrobat','acrobat'), ('adobe acrobat','adobe reader'), ('adobe',)),
}
SPECS['cimco']=AppSpec('CIMCO', SPECS['cimco'].aliases+('sim co',), ('cimco',), ('cimco',))
# Reuse previously verified service URLs and phonetic variants; no parallel stale list.
from smart_tv_apps import SERVICES
for _ident,_service in SERVICES.items():
    _prior=SPECS[_ident]
    SPECS[_ident]=AppSpec(_service.name,tuple(dict.fromkeys(_prior.aliases+tuple(folded(a) for a in _service.aliases))),
                         _prior.products,_prior.publishers,_service.url)

for _ident in ('olm', 'vtvgo', 'zing', 'zalo'):
    _prior=SPECS[_ident]
    SPECS[_ident]=AppSpec(_prior.name,tuple(dict.fromkeys(_prior.aliases+tuple(a for a in SITES[_ident][2] if '.' not in a))),
                         _prior.products,_prior.publishers,SITES[_ident][1])

def key(text):
    return re.sub(r'\s+', ' ', folded(text)).strip(' .,!?:;')


@dataclass(frozen=True)
class AppRequest:
    action: str
    target: str = ''
    version: str = ''
    alias: str = ''
    canonical: str = ''


def parse_app_request(text, aliases=None):
    if not isinstance(text,str) or not text.strip() or len(text)>320:return None
    q=key(text)
    # No global edit-distance matching. These are deliberately explicit alternatives.
    q=re.sub(r'^(?:hay|lam on|giup anh|giup toi|cho anh|cho toi)\s+','',q)
    if q in {'lam moi danh sach ung dung','cap nhat danh sach ung dung','quet lai ung dung'}:
        return AppRequest('refresh')
    confirm=re.fullmatch(r'xac nhan ten ung dung (.+)',q)
    if confirm:return AppRequest('approve',alias=confirm[1])
    learn=re.fullmatch(r'hoc ten (.+?) cho (.+)',q)
    table={alias:target for target,spec in SPECS.items() for alias in spec.aliases}
    table.update(aliases or {})
    if learn:
        return AppRequest('learn',table.get(learn[2],''),alias=learn[1])
    correction=re.fullmatch(r'khong\s*,?\s+(?:anh|toi) muon (.+)',q)
    focus=re.fullmatch(r'(?:chuyen sang(?: cua so)?|mo lai cua so|hien cua so)\s+(.+)',q)
    opening=re.fullmatch(r'(?:mo|bat|khoi dong|khoi chay)\s+(?:(?:phan mem|ung dung)\s+)?(.+)',q)
    if not (correction or focus or opening):return None
    name=(correction or focus or opening)[1]
    name=re.sub(r'\s+(?:len|di|nhe|giup anh|giup toi|cho anh|cho toi|cho anh xem)$','',name)
    version=''
    vm=re.fullmatch(r'(.+?)\s+(?:phien ban\s+)?(\d{1,4}(?:\.\d{1,3}){0,3})',name)
    if vm and vm[1] in table:name,version=vm.groups()
    target=table.get(name,'')
    if name in {'visual','studio','visual code hay visual studio'}:
        return AppRequest('ambiguous',alias=name)
    if target:return AppRequest('focus' if focus else 'launch',target,version,name)
    if focus or correction or re.match(r'^(?:mo|bat|khoi dong|khoi chay)\s+(?:phan mem|ung dung)\s+',q):
        return AppRequest('unknown',alias='[unknown]')
    return None  # Preserve G4.2 arbitrary website navigation and Google search.


class AliasStore:
    """Only fresh-wake confirmation can commit a pending alias (30 seconds, RAM only)."""
    def __init__(self,path,clock=time.monotonic):
        self.path=Path(path);self.clock=clock;self.lock=threading.RLock();self.pending=None
        self.aliases={};self.defaults={};self.mappings=[];self.extensions={}
        self.load_error=False
        try:self.load()
        except (OSError,ValueError,TypeError):
            self.load_error=True
            print('[Từ vựng ứng dụng]: Cấu hình không hợp lệ; giữ nguyên file, chỉ dùng tên mặc định.')

    @staticmethod
    def validate(data):
        if not isinstance(data,dict) or set(data)-{'schema','aliases','defaults','mappings','applications'} or data.get('schema')!=1:
            raise ValueError('Invalid app vocabulary schema')
        aliases=data.get('aliases',{});defaults=data.get('defaults',{});mappings=data.get('mappings',[]);extensions=data.get('applications',{})
        if not isinstance(extensions,dict) or len(extensions)>40:raise ValueError('Invalid apps')
        for ident,row in extensions.items():
            if not re.fullmatch(r'owner_[a-z0-9_]{1,32}',ident) or not isinstance(row,dict) or set(row)!={'name','aliases','products','publishers'}:raise ValueError('Invalid owner app')
            if not isinstance(row['name'],str) or not re.fullmatch(r'[\w .+()-]{1,80}',row['name']):raise ValueError('Invalid name')
            for field in ('aliases','products','publishers'):
                if not isinstance(row[field],list) or not 1<=len(row[field])<=20 or any(not isinstance(v,str) or not re.fullmatch(r'[\w .+()-]{1,80}',v) for v in row[field]):raise ValueError('Invalid identity')
        targets=set(SPECS)|set(extensions)
        if not isinstance(aliases,dict) or len(aliases)>100 or not isinstance(defaults,dict) or not isinstance(mappings,list) or len(mappings)>40:raise ValueError('Invalid vocabulary')
        reserved={a:t for t,s in SPECS.items() for a in s.aliases}
        for ident,row in extensions.items():
            for value in row['aliases']:
                alias=key(value)
                if alias in reserved or not re.fullmatch(r'[a-z0-9][a-z0-9 .-]{0,59}',alias):raise ValueError('Owner alias conflicts with built-in vocabulary')
                reserved[alias]=ident
        for alias,target in aliases.items():
            if not isinstance(alias,str) or not re.fullmatch(r'[a-z0-9][a-z0-9 .-]{0,59}',alias) or target not in targets or (alias in reserved and reserved[alias]!=target):raise ValueError('Invalid alias')
            if re.search(r'\b(?:mo|bat|gui|xoa|tat|dong|meo)\b',alias):raise ValueError('Alias contains control words')
        for target,version in defaults.items():
            if target not in targets or not isinstance(version,str) or not re.fullmatch(r'\d{1,4}(?:\.\d{1,4}){0,3}',version):raise ValueError('Invalid default')
        for row in mappings:
            if not isinstance(row,dict) or set(row)!={'app','path','sha256'} or row['app'] not in targets or not isinstance(row['path'],str) or not re.fullmatch(r'[A-Za-z]:\\[^:\r\n\x00"<>|?*]+\.exe',row['path'],re.I) or not re.fullmatch(r'[0-9a-f]{64}',str(row['sha256'])):raise ValueError('Mapping requires absolute exe and owner SHA256')
        return data

    def load(self):
        if not self.path.exists():return
        if self.path.stat().st_size>65536:raise ValueError('Vocabulary too large')
        data=self.validate(json.loads(self.path.read_text(encoding='utf-8')))
        self.aliases=dict(data.get('aliases',{}));self.defaults=dict(data.get('defaults',{}))
        self.mappings=list(data.get('mappings',[]));self.extensions=dict(data.get('applications',{}))

    def specs(self):
        return {**SPECS,**{k:AppSpec(v['name'],tuple(key(a) for a in v['aliases']),tuple(v['products']),tuple(v['publishers'])) for k,v in self.extensions.items()}}

    def vocabulary(self):
        return {**{key(a):k for k,s in self.specs().items() for a in s.aliases},**self.aliases}

    def propose(self,alias,target):
        if self.load_error:raise ValueError('Repair owner vocabulary before saving')
        alias=key(alias)
        self.validate({'schema':1,'aliases':{alias:target},'applications':self.extensions})
        with self.lock:self.pending=(alias,target,self.clock()+30)

    def approve(self,alias):
        with self.lock:
            if self.load_error:return False
            pending,self.pending=self.pending,None
            if not pending or self.clock()>pending[2] or key(alias)!=pending[0]:return False
            self._save({**self.aliases,pending[0]:pending[1]});return True

    def _save(self,aliases):
        data=self.validate({'schema':1,'aliases':aliases,'defaults':self.defaults,'mappings':self.mappings,'applications':self.extensions})
        # Exclusive temporary file + fsync + same-directory replace. Every change keeps the prior file.
        self.path.parent.mkdir(parents=True,exist_ok=True)
        if self.path.exists():
            backup=self.path.with_name(self.path.name+'.'+str(time.time_ns())+'.bak')
            shutil.copy2(self.path,backup)
        fd,tmp=tempfile.mkstemp(prefix=self.path.name+'.',suffix='.tmp',dir=self.path.parent)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as stream:
                json.dump(data,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
            os.replace(tmp,self.path);self.aliases=dict(aliases)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
