"""Bounded filename-only local search inside owner-selected roots. No indexing."""
from dataclasses import dataclass
from datetime import datetime,timedelta
import json,os,re,stat,time
from pathlib import Path
from ai_pc_organizer import key,VIETNAM

EXTENSIONS={'.pdf','.txt','.md','.docx','.xlsx','.pptx','.csv','.odt','.ods','.dwg','.dxf','.step','.stp','.iges','.igs','.png','.jpg','.jpeg'}
EXCLUDED={'.git','.codex','.agents','.aws','node_modules','__pycache__','venv','.venv','ai-pc','smart_tv_backups','ai-smart-tv-g4.4-restored'}


@dataclass(frozen=True)
class FileResult:
    path:Path
    directory:bool
    device:int
    inode:int
    modified_ns:int


def reparse(path):
    details=path.lstat()
    # OneDrive cloud placeholders/offline files are not fetched by searching.
    attributes=getattr(details,'st_file_attributes',0)
    cloud=(getattr(details,'st_reparse_tag',0)&0xFFFF0FFF)==0x9000001A
    return path.is_symlink() or bool(attributes&(0x1000|0x40000|0x400000)) or bool(attributes&0x400 and not cloud)


class LocalFiles:
    def __init__(self,root,*,clock=time.monotonic):
        self.root=Path(root);self.clock=clock;self.results=[];self.expires=0.

    def roots(self):
        path=self.root/'ai_pc_productivity_config.json'
        if not path.exists():return []
        data=json.loads(path.read_text(encoding='utf-8'));values=data.get('search_roots')
        if not isinstance(values,list) or len(values)>8 or any(not isinstance(v,str) or not v for v in values):raise ValueError('Danh sách thư mục không hợp lệ.')
        result=[]
        for value in values:
            candidate=Path(value)
            if not candidate.is_absolute() or str(candidate).startswith(('\\\\','//')):raise ValueError('Chỉ cho phép đường dẫn ổ đĩa cục bộ.')
            if candidate.is_dir():result.append(candidate.resolve())
        return list(dict.fromkeys(result))

    def allowed(self,path):
        try:
            path=Path(path)
            if not path.is_absolute() or str(path).startswith(('\\\\','//')):return False
            resolved=path.resolve(strict=True)
            for root in self.roots():
                try:relative=path.relative_to(root);resolved.relative_to(root)
                except ValueError:continue
                current=root
                # Reject symlinks/junctions at every descendant, including target.
                for part in relative.parts:
                    current=current/part
                    if part.lower() in EXCLUDED or reparse(current):break
                else:
                    details=path.stat()
                    return path.is_dir() or (stat.S_ISREG(details.st_mode) and details.st_nlink==1 and path.suffix.lower() in EXTENSIONS)
            return False
        except (OSError,ValueError):return False

    def search(self,query,*,directories=False,drawing=False,now=None,max_entries=6000,seconds=1.2):
        self.results=[];self.expires=0
        roots=self.roots()
        if not roots:raise ValueError('Chưa chọn thư mục tìm kiếm trong Cài đặt.')
        q=key(query);yesterday='hom qua' in q;today='hom nay' in q
        q=re.sub(r'\b(hom qua|hom nay)\b','',q).strip()
        tokens=q.split()
        if not tokens and not yesterday and not today and not drawing:raise ValueError('Anh nói thêm tên tài liệu cần tìm.')
        day=(now or datetime.now(VIETNAM)).astimezone(VIETNAM).date()-timedelta(days=int(yesterday))
        started=self.clock();count=0;truncated=False;found={};stack=list(reversed(roots))
        while stack:
            if count>=max_entries or self.clock()-started>=seconds:truncated=True;break
            directory=stack.pop()
            try:
                with os.scandir(directory) as entries:
                    for item in entries:
                        count+=1
                        if count>max_entries or self.clock()-started>=seconds:truncated=True;break
                        path=Path(item.path)
                        if item.name.lower() in EXCLUDED or item.name.startswith('.') or reparse(path):continue
                        is_directory=item.is_dir(follow_symlinks=False)
                        if is_directory:stack.append(path)
                        if directories!=is_directory or not (is_directory or path.suffix.lower() in EXTENSIONS):continue
                        if drawing and path.suffix.lower() not in {'.dwg','.dxf','.step','.stp','.iges','.igs','.pdf'}:continue
                        name=key(path.stem);matches=all(t in name for t in tokens)
                        if not matches:continue
                        # Windows DirEntry.stat may omit file identity fields; use
                        # Path.stat both here and immediately before opening.
                        data=path.stat(follow_symlinks=False)
                        if (today or yesterday) and datetime.fromtimestamp(data.st_mtime,VIETNAM).date()!=day:continue
                        if self.allowed(path):found[str(path)]=FileResult(path,is_directory,data.st_dev,data.st_ino,data.st_mtime_ns)
                        if len(found)>=20:truncated=True;break
                if truncated:break
            except OSError:continue
        if len(found)>10:truncated=True
        self.results=sorted(found.values(),key=lambda f:(-f.modified_ns,str(f.path).casefold()))[:10]
        self.expires=self.clock()+90
        return self.results,truncated

    def open_result(self,number,*,opener=None):
        if type(number) is not int or not 1<=number<=len(self.results) or self.clock()>self.expires:
            raise ValueError('Danh sách đã hết hạn hoặc số chọn không hợp lệ. Anh tìm lại nhé.')
        result=self.results[number-1]
        if not self.allowed(result.path):raise ValueError('Tài liệu không còn ở phạm vi được phép.')
        data=result.path.stat()
        if (data.st_dev,data.st_ino,data.st_mtime_ns)!=(result.device,result.inode,result.modified_ns):
            raise ValueError('Tài liệu đã đổi sau khi tìm. Anh tìm lại trước khi mở.')
        (opener or os.startfile)(str(result.path))
        return result
