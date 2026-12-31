"""Bounded, verified local app discovery. No speech is interpolated into a shell."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import webbrowser
from urllib.parse import urlsplit
from smart_tv_app_registry import AliasStore, AppRequest, SPECS, key, parse_app_request


SOURCES={'start_apps','start_menu','app_paths','known_directory','owner_mapping'}
BLOCKED={'cmd.exe','powershell.exe','pwsh.exe','wscript.exe','cscript.exe','mshta.exe','rundll32.exe','regsvr32.exe','python.exe','pythonw.exe','conhost.exe','explorer.exe','setup.exe','update.exe','uninstall.exe','installer.exe'}
MAIN_EXECUTABLES={
    'vscode':{'code.exe'},'visualstudio':{'devenv.exe'},'inventor':{'inventor.exe'},
    'acrobat':{'acrobat.exe','acrord32.exe'},'nx':{'ugraf.exe','nx.exe'},'cimco_edit':{'cimcoedit.exe'},
    'chrome':{'chrome.exe'},'edge':{'msedge.exe'},'vlc':{'vlc.exe'},'zalo':{'zalo.exe'},
}


def file_sha(path):
    with open(path,'rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


@dataclass(frozen=True)
class Candidate:
    app: str
    path: str
    sha256: str
    source: str
    version: str = ''
    aumid: str = ''
    args: tuple = ()
    origin: str = ''


@dataclass(frozen=True)
class Outcome:
    status: str
    message: str
    source: str = ''
    confirmed: bool = False


def within(path,root):
    try:return os.path.commonpath([str(path).casefold(),str(root).casefold()])==str(root).casefold()
    except ValueError:return False


def version_matches(value,requested):
    return bool(re.fullmatch(re.escape(requested)+r'(?:[., ]\d+)*',value))


def validate_row(row,specs,approved_roots,mappings):
    """All paths originate in the local probe; distrust names/shortcut arguments anyway."""
    if not isinstance(row,dict) or row.get('source') not in SOURCES:return None
    if row.get('signature')=='HashMismatch':return None
    path=row.get('path','')
    if not isinstance(path,str) or not path or len(path)>1024 or any(c in path for c in '\r\n\x00'):return None
    if os.name=='nt' and (path.startswith('\\\\') or ':' in path[2:]):return None
    p=Path(path)
    try:
        if not p.is_absolute() or not p.is_file() or p.is_symlink() or p.suffix.casefold()!='.exe' or p.name.casefold() in BLOCKED:return None
        resolved=p.resolve(strict=True)
        digest=file_sha(resolved)
    except OSError:return None
    owner=next((m for m in mappings if str(Path(m['path']).resolve()).casefold()==str(resolved).casefold() and m['sha256']==digest),None)
    if not owner and not any(within(resolved,Path(r).resolve()) for r in approved_roots):return None
    if row.get('sha256')!=digest:return None
    product=key(str(row.get('product','')));company=key(str(row.get('company','')))
    signer=key(str(row.get('signer','')));name=key(str(row.get('name','')))
    # A valid signature plus publisher and ProductName is required for automatic recognition.
    # Explicit owner hash mappings can authorize unsigned CAD/CAM tools without guessing.
    targets=[]
    for app,spec in specs.items():
        identity=(any(re.search(r'(?<!\w)'+re.escape(key(v))+r'(?!\w)',product) for v in spec.products)
            and any(key(v) in company and key(v) in signer for v in spec.publishers)
            and row.get('signature')=='Valid')
        if app=='visualstudio' and 'visual studio code' in product:identity=False
        if identity and (app not in MAIN_EXECUTABLES or resolved.name.casefold() in MAIN_EXECUTABLES[app]):targets.append(app)
    # Pin verified Store identity, not a guessed AUMID. Store product 9NT1R1C2HH7J
    # independently resolves to this family (OpenAI official help -> Microsoft Store).
    family='OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0'
    if (row.get('package_store_trusted') is True and row.get('package_verified') is True
            and row.get('package_family')==family and str(row.get('aumid','')).startswith(family+'!')
            and product in {'chatgpt','chatgpt classic'} and company=='openai'):
        targets=['chatgpt']
    if owner:targets=[owner['app']]
    # CIMCO Edit is a specific product, not a second ambiguous registration of generic CIMCO.
    if 'cimco_edit' in targets:targets.remove('cimco') if 'cimco' in targets else None
    args=row.get('args',[]);origin=row.get('origin','')
    if not isinstance(args,list) or len(args)>6 or any(not isinstance(a,str) or len(a)>200 for a in args):return None
    if args:
        # Registered PWA only: origin must come from a local installed-app manifest,
        # not a shortcut name or browser window title. Arbitrary --app URLs rejected.
        if not all(re.fullmatch(r'--(?:app-id=[a-p]{32}|profile-directory=(?:Default|Profile \d+))',a) for a in args):return None
        if sum(a.startswith('--app-id=') for a in args)!=1 or not row.get('pwa_manifest_verified'):return None
        targets=[app for app,spec in specs.items() if spec.web and origin.startswith('https://')
                 and urlsplit(origin).netloc==urlsplit(spec.web).netloc and urlsplit(origin).path in {'','/'}
                 and name in {key(a) for a in spec.aliases}]
        browser_identity=(product in {'google chrome','microsoft edge'} and row.get('signature')=='Valid' and
                          any(v in company and v in signer for v in ('google','microsoft')))
        if not browser_identity:return None
    elif origin:return None
    aumid=row.get('aumid','')
    if aumid:
        if not isinstance(aumid,str) or not re.fullmatch(r'[A-Za-z0-9_.-]+_[A-Za-z0-9]+![A-Za-z0-9_.-]+',aumid) or row.get('package_verified') is not True:return None
    version=str(row.get('version',''))[:60]
    if not re.fullmatch(r'[\w .,()-]{0,60}',version):version=''
    if len(targets)!=1:return None
    return Candidate(targets[0],str(resolved),digest,row['source'],version,aumid,tuple(args),origin)


class WindowsDiscovery:
    def __init__(self,helper=None):
        self.helper=Path(helper) if helper else Path(__file__).with_name('smart_tv_app_host.ps1')
        self.lock=threading.Lock();self.processes=set();self.closed=False;self.owner_products=[]

    def exchange(self,payload,timeout=25):
        with self.lock:
            if self.closed:raise OSError('App host closed')
            process=subprocess.Popen(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(self.helper)],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,
                encoding='utf-8',errors='strict',creationflags=0x08000000)
            self.processes.add(process)
        try:
            stdout,_=process.communicate(json.dumps(payload,ensure_ascii=True),timeout=timeout)
            if process.returncode:raise OSError('App host failed')
        except subprocess.TimeoutExpired:
            process.kill();process.communicate();raise
        finally:
            with self.lock:self.processes.discard(process)
        if len(stdout)>4_000_000:raise ValueError('App probe result too large')
        data=json.loads(stdout)
        if not isinstance(data,dict):raise ValueError('Invalid app probe result')
        return data

    def discover(self,mappings):return self.exchange({'action':'discover','mappings':mappings,'owner_products':self.owner_products},40)

    def focus(self,candidate,expected):
        return self.exchange({'action':'focus','candidate':candidate.__dict__,'expected':str(expected or 0)},12)

    def launch(self,candidate):
        # Fresh validation in the host immediately before the native start operation.
        return self.exchange({'action':'launch','candidate':candidate.__dict__},12)

    def close(self):
        with self.lock:
            self.closed=True
            for process in tuple(self.processes):
                if process.poll() is None:process.kill()  # Only this engine's owned hosts.


class ApplicationEngine:
    def __init__(self,store=None,backend=None,clock=time.monotonic,allow_web=True):
        self.store=store or AliasStore(Path(__file__).with_name('smart_tv_app_aliases.json'))
        self.backend=backend or WindowsDiscovery();self.clock=clock;self.allow_web=allow_web
        self.lock=threading.RLock();self.cache=None;self.cache_at=float('-inf');self.last_diagnostic={};self.complete=False;self.incomplete_apps={'*'}
        self.recent={};self.events={};self.closed=False;self.pending_launches={};self.rejected=set()
        self.discovery_retry_at=0.

    def refresh(self):
        if isinstance(self.backend,WindowsDiscovery):
            self.backend.owner_products=[v for s in self.store.extensions.values() for v in s['products']]
        data=self.backend.discover(self.store.mappings)
        rows=data.get('candidates');roots=data.get('approved_roots')
        if type(data.get('complete')) is not bool or not isinstance(rows,list) or len(rows)>1500 or not isinstance(roots,list):
            self.cache=None;raise ValueError('Invalid discovery result')
        candidates={};rejected=set()
        for row in rows:
            candidate=validate_row(row,self.store.specs(),roots,self.store.mappings)
            if candidate:
                # Same actual executable/AUMID/PWA is one installation, even with several shortcuts.
                token=(candidate.app,candidate.path.casefold(),candidate.args)
                prior=candidates.get(token)
                if prior and prior.aumid and candidate.aumid and prior.aumid!=candidate.aumid:
                    candidates[(*token,candidate.aumid)]=candidate  # Distinct activations remain ambiguous.
                elif (prior is None or (candidate.aumid and not prior.aumid)
                      or (not prior.aumid and prior.source=='known_directory' and candidate.source!='known_directory')):
                    candidates[token]=candidate
            else:
                # Recognition only for an honest rejection report, never for execution.
                product=key(str(row.get('product','')))
                for app,spec in self.store.specs().items():
                    if any(re.search(r'(?<!\w)'+re.escape(key(v))+r'(?!\w)',product) for v in spec.products):rejected.add(app)
        with self.lock:
            self.discovery_retry_at=0.
            self.cache=list(candidates.values());self.cache_at=self.clock();self.rejected=rejected;self.complete=data['complete']
            partial=data.get('incomplete_apps',['*'])
            self.incomplete_apps=set(partial) if isinstance(partial,list) and all(isinstance(v,str) for v in partial) else {'*'}
        return tuple(self.cache)

    def invalidate(self):
        with self.lock:self.cache=None;self.cache_at=float('-inf')

    def select(self,request):
        if self.cache is None or self.clock()-self.cache_at>300:
            if self.clock()<self.discovery_retry_at:
                raise OSError('Application inventory temporarily unavailable')
            try:self.refresh()
            except (OSError,ValueError,TypeError,subprocess.SubprocessError):
                self.invalidate()
                self.discovery_retry_at=self.clock()+30
                raise
        apps=[c for c in self.cache if c.app==request.target or request.target=='cimco' and c.app=='cimco_edit']
        wanted=request.version or self.store.defaults.get(request.target,'')
        if wanted:apps=[c for c in apps if version_matches(c.version,wanted)]
        elif request.target=='zalo' and len(apps)>1:
            # Zalo keeps old version directories beside its signed launcher.
            # Prefer the unique executable registered by an actual shortcut/App Path;
            # never guess a version by folder name or select an unverified launcher.
            registered=[c for c in apps if c.source in {'start_menu','app_paths','start_apps'}]
            if len(registered)==1:apps=registered
        return apps

    def execute(self,request,event=None,cancel=None):
        started=self.clock();cancel=cancel or threading.Event()
        with self.lock:
            now=self.clock();token=(request.action,request.target,request.version)
            self.events={k:v for k,v in self.events.items() if now-v<60}
            self.recent={k:v for k,v in self.recent.items() if now-v<2.5}
            if (event and event.identity in self.events) or token in self.recent:return Outcome('DUPLICATE','Bỏ qua lệnh ứng dụng bị lặp.')
            if event:self.events[event.identity]=now
            self.recent[token]=now
        result=Outcome('ERROR','Không xác minh được ứng dụng; đã bỏ qua.')
        try:
            result=self._execute(request,event,cancel)
        except (OSError,ValueError,TypeError,subprocess.SubprocessError):
            self.invalidate()
        finally:
            # Fixed categories only; never save STT text, titles, path, contact or engineering files.
            self.last_diagnostic={'intent':request.action,'application':request.target if request.target in self.store.specs() else 'UNKNOWN',
                'alias_matched':bool(request.target),'source':result.source if result.source in SOURCES else '',
                'status':result.status,'confirmed':result.confirmed,'duration_ms':round((self.clock()-started)*1000,2)}
        return result

    def _execute(self,request,event,cancel):
        if self.closed or cancel.is_set():return Outcome('CANCELLED','Đã hủy lệnh ứng dụng.')
        if event and event.deadline<=time.time():return Outcome('EXPIRED','Lệnh đã quá hạn; đã bỏ qua.')
        if request.action=='ambiguous':return Outcome('AMBIGUOUS','Anh muốn mở Visual Studio Code hay Visual Studio? Hãy gọi meo meo và nói rõ tên.')
        if request.action=='unknown':return Outcome('NOT_VERIFIED','Chưa xác định đúng phần mềm. Anh hãy nói tên đầy đủ hoặc thêm ánh xạ đã xác minh trong cấu hình.')
        if request.action=='learn':
            try:self.store.propose(request.alias,request.target)
            except ValueError:return Outcome('REJECTED','Tên này không hợp lệ hoặc chưa xác định đúng ứng dụng; chưa lưu.')
            return Outcome('CONFIRMATION_REQUIRED','Chưa lưu tên mới. Trong 30 giây hãy gọi meo meo xác nhận tên ứng dụng '+request.alias+'.')
        if request.action=='approve':
            ok=self.store.approve(request.alias)
            return Outcome('SAVED' if ok else 'REJECTED','Đã lưu tên ứng dụng.' if ok else 'Không có tên ứng dụng đang chờ xác nhận hợp lệ.')
        if request.action=='refresh':
            self.invalidate();self.refresh();return Outcome('REFRESHED','Đã làm mới danh sách ứng dụng đã xác minh.')
        specs=self.store.specs()
        if request.target not in specs:return Outcome('NOT_VERIFIED','Chưa xác định đúng phần mềm.')
        spec=specs[request.target]
        try:apps=self.select(request)
        except (OSError,ValueError,TypeError,subprocess.SubprocessError):
            self.invalidate()
            return self.web_fallback(request,spec,event,cancel,unavailable=True)
        if cancel.is_set() or self.closed:return Outcome('CANCELLED','Đã hủy lệnh ứng dụng.')
        if len(apps)>1:
            versions=', '.join(sorted(set(c.version or 'chưa rõ phiên bản' for c in apps)))
            return Outcome('AMBIGUOUS',f'Có nhiều bản {spec.name}: {versions}. Anh hãy gọi meo meo, nói tên và phiên bản, hoặc cấu hình bản mặc định.')
        if apps:
            candidate=apps[0]
            # Cache invalidation and fresh hash verification before focus/start.
            if not Path(candidate.path).is_file() or file_sha(candidate.path)!=candidate.sha256:
                self.invalidate();return Outcome('STALE','Ứng dụng đã thay đổi; anh hãy yêu cầu làm mới danh sách trước.')
            if event and event.deadline<=time.time():return Outcome('EXPIRED','Lệnh đã quá hạn; đã bỏ qua.')
            focused=self.backend.focus(candidate,event.hwnd if event else 0)
            if focused.get('status')=='FOCUSED' and focused.get('confirmed') is True:
                self.pending_launches.pop(candidate.path,None)
                return Outcome('FOCUSED',f'Đã chuyển sang {spec.name}.',candidate.source,True)
            if focused.get('status')!='NO_WINDOW':
                return Outcome('FOCUS_FAILED',f'Chưa chuyển được sang {spec.name}; không mở thêm cửa sổ.',candidate.source)
            if request.action=='focus':return Outcome('NO_WINDOW',f'Chưa có cửa sổ {spec.name} đang mở; chưa khởi động ứng dụng.',candidate.source)
            if self.clock()<self.pending_launches.get(candidate.path,0):
                return Outcome('STARTING',f'{spec.name} đã nhận yêu cầu khởi động; chưa xác nhận cửa sổ, không mở thêm phiên.',candidate.source)
            if cancel.is_set() or self.closed:return Outcome('CANCELLED','Đã hủy lệnh ứng dụng.')
            if event and event.deadline<=time.time():return Outcome('EXPIRED','Lệnh đã quá hạn; đã bỏ qua.')
            launched=self.backend.launch(candidate)
            if launched.get('requested') is True:
                self.pending_launches[candidate.path]=self.clock()+(120 if request.target in {'nx','cimco','cimco_edit'} else 30)
                # Heavy CAD/CAM launch is asynchronous. Never claim its UI is ready.
                return Outcome('LAUNCH_REQUESTED',f'Đã gửi yêu cầu mở {spec.name}; cửa sổ có thể cần thêm thời gian để khởi động.',candidate.source)
            self.invalidate();return Outcome('LAUNCH_FAILED',f'Windows chưa nhận yêu cầu mở {spec.name}.',candidate.source)
        if request.action=='focus':return Outcome('NO_WINDOW',f'Chưa có ứng dụng {spec.name} đã xác minh để chuyển cửa sổ.')
        if request.target in self.rejected or request.target=='cimco' and 'cimco_edit' in self.rejected:
            if spec.web and self.allow_web and request.action=='launch' and not request.version:
                return self.web_fallback(request,spec,event,cancel,unavailable=True)
            return Outcome('NOT_VERIFIED',f'Đã thấy {spec.name}, nhưng đường dẫn hoặc danh tính, chữ ký chưa đạt kiểm tra; chưa mở ứng dụng.')
        if not self.complete and ('*' in self.incomplete_apps or request.target in self.incomplete_apps):
            return self.web_fallback(request,spec,event,cancel,unavailable=True)
        if request.version:return Outcome('NOT_INSTALLED',f'Chưa tìm được bản {request.version} của {spec.name} đã xác minh.')
        return self.web_fallback(request,spec,event,cancel)

    def web_fallback(self,request,spec,event,cancel,*,unavailable=False):
        if cancel.is_set() or self.closed:return Outcome('CANCELLED','Đã hủy lệnh ứng dụng.')
        if event and event.deadline<=time.time():return Outcome('EXPIRED','Lệnh đã quá hạn; đã bỏ qua.')
        # Only an explicit launch may fall back, never focus or a requested version.
        if self.allow_web and spec.web and request.action=='launch' and not request.version:
            from smart_tv_web import safe_url
            try:
                if webbrowser.open(safe_url(spec.web)):
                    reason='Chưa kiểm kê được ứng dụng Windows' if unavailable else 'Chưa tìm được ứng dụng đã xác minh'
                    return Outcome('WEB_REQUESTED',f'{reason}; đã gửi yêu cầu mở website chính thức của {spec.name}.')
            except (OSError,ValueError,webbrowser.Error):pass
            return Outcome('WEB_FAILED',f'Chưa mở được website {spec.name}.')
        if unavailable:return Outcome('ERROR',f'Chưa kiểm kê được ứng dụng {spec.name}; anh thử lại hoặc nói rõ mở website.')
        return Outcome('NOT_INSTALLED',f'Chưa tìm được {spec.name} đã xác minh. Không tự cài phần mềm.')


class AppDispatcher:
    """Single bounded worker, invalidated results cannot speak; no retries of actions."""
    def __init__(self,engine,feedback):
        self.engine=engine;self.feedback=feedback;self.queue=queue.Queue(maxsize=1)
        self.lock=threading.RLock();self.thread=None;self.stopping=threading.Event();self.cancel=threading.Event()

    def start(self):
        with self.lock:
            if self.thread is None:
                self.thread=threading.Thread(target=self._worker,daemon=True,name='verified-apps');self.thread.start()

    def invalidate(self):
        with self.lock:
            self.cancel.set();self.cancel=threading.Event()
            while not self.queue.empty():
                try:self.queue.get_nowait();self.queue.task_done()
                except queue.Empty:break

    def submit(self,request,event=None):
        self.start()
        with self.lock:
            self.invalidate();cancel=self.cancel
            self.queue.put_nowait((request,event,cancel))

    def _worker(self):
        while not self.stopping.is_set():
            try:request,event,cancel=self.queue.get(timeout=.1)
            except queue.Empty:continue
            try:
                result=self.engine.execute(request,event,cancel)
                with self.lock:
                    if not self.stopping.is_set() and not cancel.is_set():self.feedback(result)
            except Exception:
                if not cancel.is_set() and not self.stopping.is_set():self.feedback(Outcome('ERROR','Bộ mở ứng dụng gặp lỗi; không tự thử lại.'))
            finally:self.queue.task_done()

    def close(self):
        self.stopping.set();self.engine.closed=True;self.invalidate()
        closer=getattr(self.engine.backend,'close',None)
        if closer:closer()
        if self.thread:self.thread.join(timeout=2)
        return self.thread is None or not self.thread.is_alive()
