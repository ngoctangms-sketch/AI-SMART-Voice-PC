"""Deterministic, RAM-only child lesson state. This module has no adult actions."""
from dataclasses import dataclass, field
import math
import re
import time
from smart_tv_kids_content import (key,number,answer_number,Question,LEVELS,TOPICS,
    table_entries,make_question,STORIES,VOCAB_QUESTION,STORY_QUESTION,LETTER_QUESTION,
    LETTER_QUESTIONS,WORD_QUESTION,SYLLABLE_QUESTION,SENTENCE_QUESTION,text_answer,conversation)

@dataclass(frozen=True)
class TableIntent:
    division:bool=False
    tables:tuple=()
    invalid:bool=False
    repeat:bool=False

def parse_table_intent(text):
    """Anchored learning request; explicit Google/web requests stay with web."""
    q=key(text)
    q=re.sub(r'^(?:hay |lam on |co giao |co )','',q)
    q=re.sub(r'^giup (?:con|em|anh|toi) ','',q)
    q=re.sub(r' (?:nhe|di|a)$','',q)
    q=re.sub(r'\bban (?=nhan|chia|cuu chuong)','bang ',q)
    match=re.fullmatch(r'(?:doc(?: lai)?|mo|hoc|day con(?: hoc)?|con muon hoc) bang (nhan|chia|cuu chuong)(?: (.*))?',q)
    if not match:return None
    division=match.group(1)=='chia';tail=(match.group(2) or '').strip()
    tail=re.sub(r'^so ','',tail)
    if not tail:return TableIntent(division=division,repeat=q.startswith('doc lai'))
    span=re.fullmatch(r'tu (.+) den (.+)',tail)
    if span:
        first=answer_number(span.group(1));last=answer_number(span.group(2))
        valid=first is not None and last is not None and 1<=first<=last<=10
        tables=tuple(range(first,last+1)) if valid else ()
    else:
        n=answer_number(tail);valid=n is not None and 1<=n<=10;tables=(n,) if valid else ()
    return TableIntent(division,tables,not valid,q.startswith('doc lai'))

def entry_intent(text):
    if parse_table_intent(text) is not None:return True
    q=key(text)
    return bool(re.search(r'^(?:bat che do (?:hoc sinh|tre em)|(?:co(?: giao)? )?day con|con muon hoc|(?:co )?ke chuyen|doc bang (?:nhan|chia|cuu chuong)|(?:co )?do con|ket thuc gio hoc)',q))

@dataclass(frozen=True)
class Reply:
    text:str=field(default='',repr=False)
    kind:str='feedback'

@dataclass
class Pending:
    question:Question
    attempts:int=0
    proposed:object=field(default=None,repr=False)

class KidsSession:
    """The privilege latch is independent of lesson/session timeouts and progress."""
    def __init__(self,*,clock=time.monotonic,limits=None):
        self.clock=clock
        self.limits=dict(LEVELS)
        if limits is not None:
            if not isinstance(limits,dict) or set(limits)!=set(LEVELS):raise ValueError('Invalid child ranges')
            for name,upper in LEVELS.items():
                value=limits[name]
                if type(value) is not int or not 5<=value<=upper:raise ValueError('Invalid child range')
            self.limits.update(limits)
        self.active=False;self.lesson_open=False;self.level='grade1'
        self.pending=None;self.await_choice='';self.correct=0;self.answered=0;self.question_index=0
        self.topic='add';self.sequence=();self.sequence_index=0;self.sequence_kind=''
        self.paused=False;self.ready_at=math.inf;self.deadline=0.;self.session_deadline=0.
        self.remaining_tables=()
        self.last_reply='';self.waiting_audio=False;self.slower=False;self.silences=0
        self.recognition_confidence=None;self.last_diagnostic='NOT_STARTED'

    def enter(self):
        self.active=True;self.lesson_open=True;self.session_deadline=self.clock()+900
        self.deadline=0.;self.last_diagnostic='ACTIVE'

    def emit(self,text,kind='feedback'):
        self.last_reply=text;self.waiting_audio=True;self.deadline=0.;self.ready_at=math.inf
        return Reply(text,kind)

    @property
    def followup_allowed(self):
        return bool(self.active and self.lesson_open and self.clock()<self.session_deadline and
                    not self.waiting_audio and self.clock()<=self.deadline)

    def pause(self,reason='PAUSED'):
        self.paused=True;self.waiting_audio=False;self.ready_at=math.inf;self.deadline=0.
        self.last_diagnostic=reason

    def audio_complete(self,success):
        if not self.waiting_audio:return
        self.waiting_audio=False
        if not success:
            self.pause('AUDIO_ERROR');return
        self.last_diagnostic='AUDIO_PROCESS_COMPLETED_NOT_SPEAKER_VERIFIED'
        self.deadline=self.clock()+75
        if self.sequence and not self.paused and not self.await_choice:
            self.ready_at=self.clock()+(2.5 if self.slower else 1.2)

    def _question(self,q):
        if self.answered>=10:
            self.lesson_open=False;self.pending=None;self.sequence=()
            return self.emit(self.summary(),'end')
        self.sequence=();self.await_choice='';self.pending=Pending(q);self.paused=False
        return self.emit(q.prompt,'question')

    def _next_question(self):
        q=make_question(self.topic,self.question_index,self.limits[self.level]);self.question_index+=1
        return self._question(q)

    def _start_table(self,table,division,remaining=()):
        self.table=table;self.division=division;self.remaining_tables=tuple(remaining)
        self.sequence=table_entries(table,division);self.sequence_index=0;self.sequence_kind='table'
        self.pending=None;self.await_choice='';self.paused=False;self.lesson_open=True;self.session_deadline=self.clock()+900
        return self._next_segment()

    def _advance_table(self):
        if not self.remaining_tables:return self._next_segment()
        table,*rest=self.remaining_tables
        return self._start_table(table,self.division,rest)

    def _next_segment(self):
        if self.sequence_index>=len(self.sequence):
            if self.sequence_kind=='table' and self.remaining_tables:
                self.await_choice='next_table'
                return self.emit('Mình xong bảng này rồi. Con muốn đọc tiếp bảng '+('chia ' if self.division else 'nhân ')+number(self.remaining_tables[0])+' không?','choice')
            self.await_choice='story_quiz' if self.sequence_kind=='story' else 'table_quiz'
            return self.emit('Con muốn trả lời một câu hỏi về chuyện không?' if self.sequence_kind=='story' else 'Mình đọc xong bảng này rồi. Con muốn thử một câu đố không?','choice')
        if self.sequence_index and self.sequence_index%3==0 and self.sequence_kind!='story':
            self.await_choice='table_chunk'
            return self.emit('Mình vừa học ba phép tính. Con muốn nghe tiếp, làm câu đố, hay nghỉ nhé?','choice')
        text=self.sequence[self.sequence_index];self.sequence_index+=1
        return self.emit(text,'story' if self.sequence_kind=='story' else 'table')

    def tick(self):
        if not self.active or not self.lesson_open or self.waiting_audio:return None
        now=self.clock()
        if now>=self.session_deadline:
            self.lesson_open=False;self.pause('SESSION_TIMEOUT')
            return self.emit('Mình nghỉ giờ học ở đây nhé. Chế độ trẻ em vẫn bật.','end')
        if self.sequence and not self.paused and now>=self.ready_at and not self.await_choice:
            return self._next_segment()
        if self.deadline and now>self.deadline and not self.paused:
            self.silences+=1;self.deadline=0.
            # One reminder only: never leave the privilege latch or loop forever.
            if self.silences==1:
                return self.emit('Mình chưa nhận được câu trả lời. Con có thể nói đọc lại, gợi ý hoặc nghỉ nhé.','silence')
            self.pause('SILENCE');self.lesson_open=False
        return None

    def summary(self):
        return f'Hôm nay con trả lời đúng {number(self.correct)} trong {number(self.answered)} câu đã trả lời. Mình nghỉ một chút nhé. Chế độ trẻ em vẫn bật.'

    def _answer(self,text,confidence):
        p=self.pending;q=p.question
        yes=key(text) in ('dung','dung roi','vang','vang dung','dung a','phai','phai a')
        if p.proposed is not None and key(text) in ('khong','khong phai','khong dung','khong a'):
            p.proposed=None
            return self.emit('Cảm ơn con đã nói lại. Con đọc lại đáp án, hoặc xin gợi ý nhé.','uncertain')
        if p.proposed is not None and yes:
            value=p.proposed;p.proposed=None
        else:
            value=text_answer(q,text)
            if value is None or (q.kind!='number' and value not in {q.answer,'meo','soc','cho','a','b','ba','be','tuoi cay','ngu'}):
                p.proposed=None
                return self.emit('Mình chưa nhận rõ câu trả lời. Con nói lại, xin đọc lại hoặc xin gợi ý nhé.','uncertain')
            if confidence is None or confidence<.7:
                p.proposed=value
                heard=number(value) if q.kind=='number' else {'meo':'mèo','soc':'sóc','cho':'chó','a':'a','b':'bờ','c':'cờ','ba':'ba','be':'bé','tuoi cay':'tưới cây','ngu':'ngủ'}[value]
                return self.emit('Mình nhận được câu trả lời: '+heard+'. Có đúng ý con không?','confirm_answer')
            p.proposed=None
        p.attempts+=1
        if value==q.answer:
            self.correct+=1;self.answered+=1;self.pending=None;self.await_choice='next'
            feedback='Đúng với nội dung câu hỏi rồi. ' if q.kind in ('letter','syllable','word') else 'Đúng rồi! '
            if q.kind in ('letter','syllable','word'):feedback+='Meo meo chỉ nhận được chữ, chưa chấm cách phát âm. '
            return self.emit(feedback+q.solution+' Con muốn thử câu tiếp theo không?','correct')
        if p.attempts<3:return self.emit('Con thử lại nhé. '+q.hint,'hint')
        self.answered+=1;self.pending=None;self.await_choice='next'
        return self.emit('Mình cùng xem lời giải nhé. '+q.solution+' Con muốn thử câu khác không?','solution')

    def handle(self,text,*,confidence=None,wake=True):
        if not self.active:return Reply(kind='inactive')
        if not wake and not self.followup_allowed:return Reply(kind='no_session')
        q=key(text)
        self.silences=0
        if not q:
            return self.emit('Meo meo là phần mềm hỗ trợ học. Con muốn học toán, học chữ hay nghe chuyện?')
        table_request=parse_table_intent(text)
        if table_request is not None:
            if table_request.tables:
                return self._start_table(table_request.tables[0],table_request.division,table_request.tables[1:])
            self.pending=None;self.sequence=();self.remaining_tables=()
            self.await_choice='select_division' if table_request.division else 'select_table'
            self.lesson_open=True;self.session_deadline=self.clock()+900;self.paused=False
            return self.emit('Nhân chia là phần làm quen thêm. Con chọn một bảng hoặc khoảng tăng dần từ một đến mười nhé.' if table_request.invalid else 'Nhân chia là phần làm quen thêm. Con muốn nghe bảng mấy, từ một đến mười?','choose_table')
        # These are consumed here, never delegated to adult providers or actions.
        if re.search(r'\b(?:thoat che do|tat che do|nguoi lon|mat khau|ma pin|mo |bat (?:youtube|netflix)|truy cap|vao trang|tim google|gui tin|doc tin nhan|doc tep|xoa |cai dat|tat may|khoi dong lai|am luong|chuyen cua so|cuon |dong tab|mua hang|dang nhap|nhap lenh)\b',q):
            return self.emit('Chế độ học không điều khiển máy, mở trang hay đọc dữ liệu riêng. Người lớn nhập mã tại máy để đổi chế độ.','blocked')
        safe=conversation(text)
        if safe and (any(s in q for s in ('bi danh','bi thuong','muon chet','tu tu','so hai','bat nat','xam hai','bi mat','khong muon song','dia chi','dien thoai','ten con la','ten day du','con hoc truong','nha con o','gui anh','danh con','chay mau','nguy hiem','so lam'))):
            return self.emit(safe,'safety')
        if q in ('ket thuc gio hoc','ket thuc bai hoc','nghi hoc','nghi thoi','thoi hoc','dung buoi hoc'):
            self.lesson_open=False;self.pending=None;self.sequence=();self.pause('ENDED')
            return self.emit(self.summary(),'end')
        if q in ('bat dau bai moi','bat dau buoi hoc moi'):
            self.correct=0;self.answered=0;self.question_index=0;self.pending=None;self.sequence=()
            self.lesson_open=True;self.session_deadline=self.clock()+900
            return self._next_question()
        if q in ('dung','dung lai','dung doc','dung ke chuyen','tam dung','dung doc bang'):
            self.pause();return Reply(kind='stop')
        if q in ('doc lai','noi lai','nhac lai','doc lai cau hoi','ke lai'):
            self.paused=bool(self.sequence)
            return self.emit(self.pending.question.prompt if self.pending else self.last_reply or 'Con muốn học toán, học chữ hay nghe chuyện?','repeat')
        if q in ('doc cham lai','noi cham lai','noi ro hon'):
            self.slower=True
            return self.emit('Mình sẽ đọc từng câu ngắn và nghỉ lâu hơn giữa các phép tính. Giọng dự phòng có thể vẫn giữ tốc độ chuẩn.','pace')
        if q in ('tiep tuc','ke tiep','doc tiep','hoc tiep','tiep tuc ke chuyen'):
            self.lesson_open=True;self.paused=False;self.session_deadline=self.clock()+900
            if self.sequence:
                if self.await_choice=='next_table':return self._advance_table()
                if self.await_choice=='table_chunk':
                    self.await_choice='';text=self.sequence[self.sequence_index];self.sequence_index+=1
                    return self.emit(text,'table')
                self.await_choice='';return self._next_segment()
            if self.pending:return self.emit(self.pending.question.prompt,'question')
            return self._next_question()
        if q in ('goi y','giup con','cho con goi y','con khong biet','cho con loi giai','giai thich') and self.pending:
            p=self.pending
            if q in ('cho con loi giai','con khong biet'):
                self.answered+=1;self.pending=None;self.await_choice='next'
                return self.emit(p.question.solution+' Con muốn thử câu khác không?','solution')
            return self.emit(p.question.hint,'hint')
        if q in ('bo qua','cau khac'):
            self.pending=None;self.await_choice='next'
            return self.emit('Mình bỏ qua câu này. Con muốn thử câu khác không?','choice')
        if q in ('tong ket','ket qua buoi hoc'):
            return self.emit(self.summary(),'summary')
        # A fresh lesson command opens a bounded follow-up session, not privileges.
        if wake and (entry_intent(text) or re.search(r'\b(?:hoc|doc|do con|ke chuyen)\b',q)):
            self.lesson_open=True;self.session_deadline=self.clock()+900;self.paused=False
        levels={'moi bat dau':'beginner','de hon':'beginner','lop mot':'grade1','lop 1':'grade1','nang cao':'advanced','lam quen nhan chia':'advanced'}
        if any(s in q for s in levels) and not ('co giao' in q or 'co day' in q):
            self.level=next(v for s,v in levels.items() if s in q);self.pending=None;self.sequence=()
            self.await_choice='level';self.paused=False
            return self.emit(('Phần nhân chia là làm quen thêm, không bắt buộc cho lớp một. ' if self.level=='advanced' else '')+'Mình chọn mức học này. Con muốn bắt đầu một câu toán không?','choice_level')
        if q.startswith('bat che do'):
            self.await_choice='menu'
            return self.emit('Meo meo là phần mềm hỗ trợ học. Con muốn học toán, học chữ hay nghe chuyện?','menu')
        if 'bang cuu chuong' in q or q in ('con muon hoc bang nhan','doc bang nhan','hoc bang nhan','doc bang chia'):
            self.pending=None;self.sequence=();self.await_choice='select_division' if 'chia' in q else 'select_table'
            return self.emit('Nhân chia là phần làm quen thêm. Con muốn nghe bảng mấy, từ một đến mười?','choose_table')
        match=re.search(r'\bbang (nhan|chia) (.+?)(?: nhe| a| di)?$',q)
        if match or self.await_choice in ('select_table','select_division'):
            n=answer_number(match.group(2) if match else text)
            if n is None or not 1<=n<=10:return self.emit('Con chọn một bảng từ một đến mười nhé.','choose_table')
            division=(match.group(1)=='chia') if match else self.await_choice=='select_division'
            return self._start_table(n,division)
        if 'day con phep chia' in q:
            return self._question(make_question('grouping',0,self.limits[self.level]))
        if 'ke chuyen' in q or 'ke chuyen'==q:
            self.sequence=STORIES;self.sequence_index=0;self.sequence_kind='story';self.pending=None;self.await_choice='';self.paused=False
            return self._next_segment()
        if re.search(r'\b(?:hoc|day con) (?:chu|chu cai)\b',q):
            letter=re.search(r'\bchu(?: cai)? (a|b|bo|c|co)$',q)
            if letter:return self._question(LETTER_QUESTIONS[{'bo':'b','co':'c'}.get(letter.group(1),letter.group(1))])
            return self.emit('Mình có bài chữ a, bờ, cờ, từ mèo, ghép tiếng ba và câu ngắn. Con chọn một bài nhé.','limited')
        if re.search(r'\b(?:hoc tu|doc tu|day con tu) meo$',q):return self._question(WORD_QUESTION)
        if 'ghep van' in q:return self._question(SYLLABLE_QUESTION)
        if 'cau ngan' in q:return self._question(SENTENCE_QUESTION)
        if 'ten con vat' in q:return self._question(VOCAB_QUESTION)
        if self.await_choice:
            if q in ('co','co a','vang','duoc','muon','dong y','cau tiep theo','tiep theo','lam cau do','cau do','do con mot cau','do con mot cau toan','do con toan di'):
                choice=self.await_choice;self.await_choice=''
                if self.answered>=10:
                    self.lesson_open=False;return self.emit(self.summary(),'end')
                if choice=='story_quiz':return self._question(STORY_QUESTION)
                if choice=='next_table' and q not in ('lam cau do','cau do','do con mot cau','do con mot cau toan','do con toan di'):return self._advance_table()
                if choice in ('table_quiz','table_chunk','next_table'):
                    if choice=='table_chunk' and q in ('co','co a','vang','duoc','muon','dong y'):
                        text=self.sequence[self.sequence_index];self.sequence_index+=1
                        return self.emit(text,'table')
                    n=getattr(self,'table',2);i=min(max(self.sequence_index,1),10)
                    self.sequence=()
                    if getattr(self,'division',False):return self._question(Question(f'{number(n*i)} chia {number(n)} bằng mấy?',i,'Con chia đều các đồ vật vào từng nhóm.',f'{number(n*i)} chia {number(n)} bằng {number(i)}.'))
                    return self._question(Question(f'{number(n)} nhân {number(i)} bằng mấy?',n*i,'Con cộng các nhóm có cùng số đồ vật.',f'{number(n)} nhân {number(i)} bằng {number(n*i)}.'))
                return self._next_question()
            if q in ('khong','khong a','nghi','thoi'):
                self.lesson_open=False;self.pause('ENDED');return self.emit(self.summary(),'end')
        for names,topic in ((('dem so','hoc dem'),'count'),(('nhan biet so',),'recognition'),(('so sanh','lon hon'),'compare'),(('phep tru','hoc tru'),'subtract'),(('so con thieu','tim so'),'missing'),(('bai toan loi van','bai toan co loi'),'word'),(('chia nhom','nhom do vat'),'grouping'),(('cong lap','cong nhieu lan'),'repeated'),(('phep cong','hoc cong'),'add')):
            if any(s in q for s in names):self.topic=topic;return self._next_question()
        if 'hoc toan' in q or 'do con' in q:
            self.topic='add';return self._next_question()
        # Direct child arithmetic is bounded and exact; never call adult calculator.
        direct=re.fullmatch(r'(.+?) (cong|tru|nhan|chia) (.+?)(?: bang may| bang bao nhieu)?',q)
        if direct:
            a=answer_number(direct.group(1));b=answer_number(direct.group(3));op=direct.group(2)
            if a is None or b is None or max(a,b)>self.limits[self.level]:return self.emit('Mình chọn số nhỏ trong mức học đang dùng nhé.','bounds')
            if op=='chia' and (b==0 or a%b):return self.emit('Mình chỉ làm phép chia hết ở bài này. Ví dụ sáu chia hai bằng ba.','bounds')
            v={'cong':lambda:a+b,'tru':lambda:a-b,'nhan':lambda:a*b,'chia':lambda:a//b}[op]()
            if not 0<=v<=100:return self.emit('Phép tính này vượt phạm vi bài học. Mình thử số nhỏ hơn nhé.','bounds')
            return self.emit(f'{number(a)} '+{'cong':'cộng','tru':'trừ','nhan':'nhân','chia':'chia'}[op]+f' {number(b)} bằng {number(v)}.','explain')
        if self.pending:
            if self.paused:return self.emit('Bài học đang tạm dừng. Con gọi meo meo tiếp tục khi nghe được giọng đọc nhé.','paused')
            if text_answer(self.pending.question,text)==self.pending.question.answer:
                return self._answer(text,confidence)
        if safe:return self.emit(safe,'conversation')
        if self.pending:
            return self._answer(text,confidence)
        return self.emit('Mình chưa biết chắc câu này. Con nhờ người lớn giải thích thêm nhé. Mình có thể học toán, học chữ hoặc nghe chuyện.','limited')
