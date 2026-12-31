"""Adult-only productivity routing. Dictation is data, never an app command."""
from datetime import datetime,timezone
import re,time,unicodedata
from ai_pc_organizer import Organizer,VIETNAM,amount,key,parse_time,reminder_request
from ai_pc_local_files import LocalFiles


def intent(text):
    q=key(text)
    if re.match(r'^(?:nhac(?:\s+(?:anh|toi|em|minh))?\s+|hen\s+|(?:xem|doc|huy|sua|doi)\s+(?:danh sach\s+)?nhac viec\b)',q):return 'REMINDER'
    if re.match(r'^(?:(?:tim|tim kiem)\s+(?:(?:tai lieu|tep|file|ban ve|thu muc)\b)|mo\s+thu muc\b|mo\s+ket qua\s+)',q):return 'LOCAL_FILES'
    if re.match(r'^(?:ghi chu\b|tao ghi chu\b|soan (?:van ban|ban nhap|tin nhan)\b|bat dau (?:ghi chu|soan thao)\b|(?:doc|xem|them vao|sua) ban nhap\b|(?:ket thuc|dung|huy) (?:ghi chu|soan thao)\b)',q):return 'DRAFT'
    return None


def punctuation(text):
    substitutions={'xuống dòng':'\n','dấu chấm':'.','dấu phẩy':',','dấu hỏi':'?','dấu chấm than':'!','dấu hai chấm':':'}
    for phrase in sorted(substitutions,key=len,reverse=True):
        text=re.sub(r'(?<!\w)'+phrase+r'(?!\w)',lambda _:substitutions[phrase],text,flags=re.I)
    text=re.sub(r' +([.,?!:])',r'\1',text)
    return re.sub(r' *\n *','\n',text)


class Productivity:
    def __init__(self,root,*,clock=time.monotonic,now=lambda:datetime.now(timezone.utc)):
        self.organizer=Organizer(root);self.files=LocalFiles(root);self.clock=clock;self.now=now
        self.dictation_id=None;self.until=0.;self.started=0.;self.last_poll=-100.
        self.last_draft=None;self.error='NONE'

    @property
    def dictating(self):
        if self.dictation_id is not None and (self.clock()>self.until or self.clock()-self.started>300):self.end_dictation()
        return self.dictation_id is not None

    def end_dictation(self):self.dictation_id=None;self.until=0.

    def accepts(self,text):return self.dictating or intent(text) is not None

    def handle(self,text,say,*,wake,locked=False):
        if locked:self.end_dictation();return False
        if not self.accepts(text):return False
        if not wake and not self.dictating:return True
        raw=unicodedata.normalize('NFC',text).strip();q=key(raw)
        try:
            if self.dictating:
                if q in ('ket thuc ghi chu','dung ghi chu','ket thuc soan thao','dung soan thao','luu ban nhap','huy soan thao','huy ghi chu','dung lai','im lang','huy lenh','dung khan cap'):
                    self.end_dictation();say('Đã kết thúc soạn thảo. Bản nháp vẫn được lưu trên máy; anh xem lại trong AI PC.');return True
                self.organizer.append_draft(self.dictation_id,punctuation(raw))
                self.until=self.clock()+90
                return True  # Do not talk over each dictated sentence.
            category=intent(raw)
            if category=='REMINDER':self._reminder(raw,q,say)
            elif category=='LOCAL_FILES':self._files(raw,q,say)
            elif category=='DRAFT':self._draft(raw,q,say)
        except ValueError as exc:say(str(exc))
        except Exception as exc:
            self.error=type(exc).__name__;say('Chưa thực hiện được thao tác. Dữ liệu cũ được giữ nguyên; anh thử lại sau.')
        return True

    def _reminder(self,raw,q,say):
        if re.fullmatch(r'(?:xem|doc)\s+(?:danh sach\s+)?nhac viec',q):
            rows=[r for r in self.organizer.reminders() if r['state']=='pending']
            rows.sort(key=lambda r:r['due'])
            say('Chưa có nhắc việc đang chờ.' if not rows else 'Nhắc việc đang chờ: '+'. '.join(self.describe(r) for r in rows[:5]))
            return
        cancel=re.fullmatch(r'huy nhac viec(?: so)? (.+)',q)
        if cancel:say('Đã hủy nhắc việc.' if self.organizer.cancel(amount(cancel[1])) else 'Không có nhắc việc phù hợp.');return
        change_text=re.fullmatch(r'sua nhac viec(?: so)? (.+?) thanh (.+)',q)
        if change_text:
            say('Đã sửa nội dung nhắc việc.' if self.organizer.edit_reminder(amount(change_text[1]),raw[change_text.start(2):]) else 'Chỉ sửa nội dung nhắc việc đang chờ.');return
        change=re.fullmatch(r'(?:sua|doi) nhac viec(?: so)? (.+?)\s+(?:sang\s+)?((?:luc|sau)\s+.+)',q)
        if change:
            due=parse_time(change[2],self.now())
            say('Đã đổi thời gian sang '+due.strftime('%H giờ %M ngày %d tháng %m') if self.organizer.reschedule(amount(change[1]),due,self.now()) else 'Không có nhắc việc để đổi giờ.');return
        if q.startswith(('huy ','sua ','doi ','xem ','doc ')):raise ValueError('Anh nói “hủy nhắc việc số 1” hoặc “đổi nhắc việc số 1 sang lúc 21 giờ”.')
        content,due=reminder_request(raw,self.now())
        identity=self.organizer.add_reminder(content,due,self.now())
        say(f'Đã lưu nhắc việc số {identity}, lúc '+due.strftime('%H giờ %M ngày %d tháng %m')+'. Trợ lý cần đang chạy và máy đang thức để nhắc đúng giờ.')

    @staticmethod
    def describe(row):
        return 'Số '+str(row['id'])+', '+datetime.fromtimestamp(row['due'],VIETNAM).strftime('%H giờ %M ngày %d tháng %m')+': '+row['text']

    def _files(self,raw,q,say):
        select=re.fullmatch(r'mo ket qua(?: so)? (.+)',q)
        if select:
            self.files.open_result(amount(select[1]));return
        match=re.match(r'^(?:tim(?: kiem)?|mo)\s+(tai lieu|tep|file|ban ve|thu muc)\s*(.*)$',q)
        if not match:raise ValueError('Anh nói “tìm tài liệu tên bản vẽ” hoặc “mở kết quả số 1”.')
        query=raw[match.start(2):]
        query=re.sub(r'^tên\s+','',query,flags=re.I)
        results,truncated=self.files.search(query,directories=match[1]=='thu muc',drawing=match[1]=='ban ve',now=self.now())
        if not results:
            say('Chưa tìm thấy trong phần thư mục đã kiểm tra.'+(' Phạm vi lớn; anh thêm từ khóa cụ thể.' if truncated else ' Em chỉ tìm theo tên tài liệu đã có trên máy.'));return
        description='. '.join('Số '+str(i)+': '+r.path.name+' trong '+r.path.parent.name for i,r in enumerate(results[:5],1))
        say('Tìm thấy: '+description+'. Anh nói meo meo mở kết quả số tương ứng trong 90 giây.'+(' Kết quả có giới hạn, chưa quét hết thư mục.' if truncated else ''))

    def _draft(self,raw,q,say):
        if q in ('bat dau ghi chu','bat dau soan thao'):
            self.last_draft=self.organizer.create_draft('Ghi chú '+self.now().astimezone(VIETNAM).strftime('%d-%m %H:%M'))
            self.dictation_id=self.last_draft;self.started=self.clock();self.until=self.clock()+90
            say('Đang soạn bản nháp. Sau lời này, các câu anh nói sẽ được ghi thành văn bản. Nói kết thúc ghi chú để dừng. Nội dung chưa gửi đi.');return
        if q.startswith(('ket thuc ','dung ','huy ')):say('Hiện không có phiên soạn thảo bằng giọng nói.');return
        view=re.fullmatch(r'(?:doc|xem) ban nhap(?: so)? (.+)',q)
        if view:
            row=self.organizer.draft(amount(view[1]));say('Bản nháp '+str(row['id'])+': '+(row['body'][:1500] or 'chưa có nội dung')+'. Anh kiểm tra đầy đủ trong cửa sổ AI PC.');return
        add=re.match(r'^(?:them vao|sua) ban nhap(?: so)? (\d+)\s+(.+)$',q)
        if add:
            identity=int(add[1]);body=punctuation(raw[add.start(2):])
            if q.startswith('them vao'):self.organizer.append_draft(identity,body)
            else:
                row=self.organizer.draft(identity);self.organizer.save_draft(identity,body,row['revision'])
            self.last_draft=identity;say('Đã cập nhật bản nháp số '+str(identity)+'. Chưa gửi hoặc chèn vào ứng dụng khác.');return
        match=re.match(r'^(?:tao ghi chu|ghi chu|soan van ban|soan ban nhap|soan tin nhan)\s+(.+)$',q)
        if not match:raise ValueError('Anh đọc nội dung sau “ghi chú”, hoặc nói “bắt đầu ghi chú”.')
        body=punctuation(raw[match.start(1):]);self.last_draft=self.organizer.create_draft('Bản nháp '+self.now().astimezone(VIETNAM).strftime('%d-%m %H:%M'),body)
        say('Đã lưu bản nháp số '+str(self.last_draft)+'. Anh xem lại trong cửa sổ AI PC trước khi sao chép; chưa gửi đi.')

    def tick(self,say,*,blocked=False):
        if blocked or self.dictating or self.clock()-self.last_poll<2:return
        self.last_poll=self.clock()
        try:self.organizer.deliver_due(self.now(),say);self.error='NONE'
        except Exception as exc:self.error=type(exc).__name__
