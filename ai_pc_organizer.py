"""Persistent reminders and drafts, standard SQLite, no network or OS scheduling."""
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
import re
import sqlite3
from pathlib import Path
import unicodedata

VIETNAM=timezone(timedelta(hours=7))


def key(text):
    return ''.join(c for c in unicodedata.normalize('NFD',str(text).lower()) if not unicodedata.combining(c)).replace('đ','d').strip()


def clean_text(text,maximum=500):
    if not isinstance(text,str) or not text.strip() or len(text)>maximum or any(ord(c)<32 and c not in '\n\t' for c in text):
        raise ValueError('Nội dung trống, quá dài hoặc có ký tự không hợp lệ.')
    return text.strip()


def amount(text):
    q=key(text).strip()
    if q.isascii() and q.isdigit() and len(q)<5:return int(q)
    units={'khong':0,'mot':1,'hai':2,'ba':3,'bon':4,'tu':4,'nam':5,'lam':5,'sau':6,'bay':7,'tam':8,'chin':9}
    if q in units:return units[q]
    words=q.split()
    if words==['muoi']:return 10
    if len(words)==2 and words[0]=='muoi' and words[1] in units:return 10+units[words[1]]
    if 2<=len(words)<=3 and words[0] in units and words[1]=='muoi':
        if len(words)==2:return units[words[0]]*10
        if words[2] in units:return units[words[0]]*10+units[words[2]]
    raise ValueError('Anh đọc số từ không đến chín mươi chín, hoặc dùng chữ số.')


def parse_time(text,now):
    """Parse bounded relative or explicit 24h Vietnamese time; reject past/ambiguous dates."""
    if now.tzinfo is None:raise ValueError('Thời gian hệ thống chưa có múi giờ.')
    now=now.astimezone(VIETNAM);q=key(text).strip(' .')
    relative=re.fullmatch(r'(?:sau\s+)?(.+?)\s+(giay|phut|gio)(?:\s+nua)?',q)
    if relative and (q.startswith('sau ') or q.endswith(' nua')):
        count=amount(relative[1]);seconds=count*{'giay':1,'phut':60,'gio':3600}[relative[2]]
        if not 10<=seconds<=604800:raise ValueError('Hẹn từ 10 giây đến 7 ngày.')
        return now+timedelta(seconds=seconds)
    q=re.sub(r'^luc\s+','',q)
    tomorrow='ngay mai' in q
    q=re.sub(r'\b(?:hom nay|ngay mai)\b','',q).strip()
    period=re.search(r'\b(sang|chieu|toi|trua)\b',q)
    if period:q=re.sub(r'\b(sang|chieu|toi|trua)\b','',q).strip()
    m=re.fullmatch(r'(.+?)(?:\s*:\s*|\s+gio(?:\s+)?)(.*)',q)
    if not m:raise ValueError('Anh nói giờ rõ hơn, ví dụ lúc 21 giờ hôm nay hoặc sau 20 phút.')
    hour=amount(m[1]);tail=re.sub(r'\s+phut$','',m[2].strip())
    minute=30 if tail=='ruoi' else amount(tail) if tail else 0
    if period:
        if not 1<=hour<=12:raise ValueError('Giờ sáng/chiều dùng từ 1 đến 12.')
        if period[1] in ('chieu','toi') and hour<12:hour+=12
        elif period[1]=='sang' and hour==12:hour=0
        elif period[1]=='trua' and hour!=12:raise ValueError('Anh dùng giờ 24 giờ cho rõ nhé.')
    if not 0<=hour<=23 or not 0<=minute<=59:raise ValueError('Giờ hoặc phút không hợp lệ.')
    due=now.replace(hour=hour,minute=minute,second=0,microsecond=0)+timedelta(days=int(tomorrow))
    if due<=now:raise ValueError('Giờ này đã qua hôm nay. Anh thêm “ngày mai” hoặc nói giờ mới.')
    return due


def reminder_request(text,now):
    """Return content/due only for an explicit new reminder; invalid syntax is consumed upstream."""
    raw=unicodedata.normalize('NFC',text).strip();q=key(raw)
    start=re.match(r'^(?:nhac(?:\s+(?:anh|toi|em|minh))?|hen)\s+',q)
    if not start:raise ValueError('Anh nói “nhắc anh nghỉ giải lao sau 20 phút”.')
    body=raw[start.end():];fold=key(body)
    # Time-first: hẹn 20 phút nữa nghỉ giải lao / nhắc anh sau 20 phút uống nước.
    m=re.match(r'^((?:sau\s+)?[\w ]+?\s+(?:giay|phut|gio)\s+nua|sau\s+[\w ]+?\s+(?:giay|phut|gio))\s+(.+)$',fold)
    if m:return clean_text(body[m.start(2):]),parse_time(m[1],now)
    split=list(re.finditer(r'\s+(luc|sau)\s+',fold))
    if not split:raise ValueError('Chưa rõ thời gian. Ví dụ “nhắc anh uống nước lúc 21 giờ”.')
    boundary=split[-1]
    return clean_text(body[:boundary.start()]),parse_time(body[boundary.start():].strip(),now)


class Organizer:
    def __init__(self,root):self.path=Path(root)/'ai_pc_organizer.sqlite3'

    @contextmanager
    def db(self):
        # Lazy initialization: importing the assistant never creates personal data.
        connection=sqlite3.connect(self.path,timeout=1.5)
        connection.row_factory=sqlite3.Row
        try:
            connection.execute('PRAGMA busy_timeout=1500')
            version=connection.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0,1):raise ValueError('Phiên bản dữ liệu chưa được hỗ trợ; giữ nguyên file.')
            if version==0:
                connection.execute('CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, due REAL NOT NULL, state TEXT NOT NULL DEFAULT \'pending\', created REAL NOT NULL)')
                connection.execute('CREATE TABLE IF NOT EXISTS drafts (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, body TEXT NOT NULL, updated REAL NOT NULL, revision INTEGER NOT NULL DEFAULT 1)')
                connection.execute('PRAGMA user_version=1')
                connection.commit()
            yield connection
            connection.commit()
        except Exception:connection.rollback();raise
        finally:connection.close()

    def add_reminder(self,text,due,now):
        text=clean_text(text)
        if due.tzinfo is None or now.tzinfo is None or not 0<(due-now).total_seconds()<=366*86400:
            raise ValueError('Thời gian nhắc phải ở tương lai, tối đa một năm.')
        with self.db() as db:
            if db.execute("SELECT count(*) FROM reminders WHERE state='pending'").fetchone()[0]>=200:raise ValueError('Đã có 200 nhắc việc; hủy bớt trước khi thêm.')
            return db.execute('INSERT INTO reminders(text,due,created) VALUES(?,?,?)',(text,due.timestamp(),now.timestamp())).lastrowid

    def reminders(self):
        with self.db() as db:return [dict(r) for r in db.execute("SELECT * FROM reminders ORDER BY CASE state WHEN 'pending' THEN 0 ELSE 1 END,due DESC LIMIT 250")]

    def cancel(self,identity):
        with self.db() as db:
            return db.execute("UPDATE reminders SET state='cancelled' WHERE id=? AND state IN ('pending','queued','missed')",(int(identity),)).rowcount==1

    def reschedule(self,identity,due,now):
        if due.tzinfo is None or now.tzinfo is None or not 0<(due-now).total_seconds()<=366*86400:raise ValueError('Giờ mới không hợp lệ.')
        with self.db() as db:return db.execute("UPDATE reminders SET due=?,state='pending' WHERE id=? AND state!='cancelled'",(due.timestamp(),int(identity))).rowcount==1

    def edit_reminder(self,identity,text):
        text=clean_text(text)
        with self.db() as db:return db.execute("UPDATE reminders SET text=? WHERE id=? AND state='pending'",(text,int(identity))).rowcount==1

    def deliver_due(self,now,say):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE reminders SET state='missed' WHERE state='pending' AND due<?",(now.timestamp()-86400,))
            row=db.execute("SELECT * FROM reminders WHERE state='pending' AND due<=? ORDER BY due,id LIMIT 1",(now.timestamp(),)).fetchone()
            if row is None:return None
            due=datetime.fromtimestamp(row['due'],VIETNAM)
            prefix='Nhắc việc đã đến hạn lúc '+due.strftime('%H giờ %M ngày %d tháng %m') if now.timestamp()-row['due']>120 else 'Đến giờ nhắc việc'
            if say(prefix+': '+row['text']) is not True:return None
            # queued is deliberately NOT a claim of physical playback/delivery.
            db.execute("UPDATE reminders SET state='queued' WHERE id=? AND state='pending'",(row['id'],))
            return row['id']

    def create_draft(self,title,body='',now=None):
        title=clean_text(title,100)
        if body:body=clean_text(body,20000)
        with self.db() as db:
            if db.execute('SELECT count(*) FROM drafts').fetchone()[0]>=500:raise ValueError('Đã có 500 bản nháp.')
            return db.execute('INSERT INTO drafts(title,body,updated) VALUES(?,?,?)',(title,body,(now or datetime.now(timezone.utc)).timestamp())).lastrowid

    def drafts(self):
        with self.db() as db:return [dict(r) for r in db.execute('SELECT * FROM drafts ORDER BY updated DESC LIMIT 500')]

    def draft(self,identity):
        with self.db() as db:
            row=db.execute('SELECT * FROM drafts WHERE id=?',(int(identity),)).fetchone()
            if row is None:raise ValueError('Không có bản nháp này.')
            return dict(row)

    def save_draft(self,identity,body,revision):
        if not isinstance(body,str) or len(body)>20000 or any(ord(c)<32 and c not in '\n\t' for c in body):
            raise ValueError('Bản nháp quá dài hoặc có ký tự không hợp lệ.')
        with self.db() as db:
            if db.execute('UPDATE drafts SET body=?,revision=revision+1,updated=? WHERE id=? AND revision=?',(body,datetime.now(timezone.utc).timestamp(),int(identity),int(revision))).rowcount!=1:
                raise ValueError('Bản nháp đã đổi. Tải lại trước khi lưu để tránh mất nội dung.')

    def append_draft(self,identity,text):
        row=self.draft(identity)
        if text=='\n':body=row['body']+'\n'
        else:body=row['body']+(' ' if row['body'] and not row['body'].endswith('\n') else '')+clean_text(text,2000)
        self.save_draft(identity,body,row['revision'])
