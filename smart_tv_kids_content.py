"""Small original Vietnamese lessons. No network, evaluation, files or child data."""
from dataclasses import dataclass
import re
import unicodedata

def key(text):
    value=''.join(c for c in unicodedata.normalize('NFD',str(text).casefold()) if not unicodedata.combining(c)).replace('đ','d')
    return re.sub(r'\s+',' ',re.sub(r'[^a-z0-9+*/=\- ]',' ',value)).strip()

def number(value):
    from smart_tv_speech_text import integer_words
    if type(value) is not int or not 0<=value<=100:raise ValueError('Lesson number outside 0..100')
    return integer_words(value)

def answer_number(text):
    """Full-string bounded grammar, not a digit search through arbitrary speech."""
    q=key(text)
    q=re.sub(r'^(?:(?:dap an|ket qua)(?: la)?|(?:con )?(?:tra loi|nghi la)|bang|la) ','',q)
    q=re.sub(r' (?:a|nhe|co oi|thua co)$','',q)
    if q.isdigit():return int(q) if len(q)<=3 and int(q)<=100 else None
    # Enumerate the finite accepted range: accents and STT variants only.
    for n in range(101):
        canonical=key(number(n))
        variants={canonical,canonical.replace('nghin','ngan'),canonical.replace('linh','le'),canonical.replace('bon','tu'),canonical.replace('lam','nam')}
        if q in variants:return n
    return None

@dataclass(frozen=True)
class Question:
    prompt:str
    answer:object
    hint:str
    solution:str
    kind:str='number'

LEVELS={'beginner':10,'grade1':20,'advanced':100}
TOPICS=('count','recognition','compare','add','subtract','missing','word','grouping','repeated')

def table_entries(table, division=False):
    if type(table) is not int or not 1<=table<=10:raise ValueError('Table must be 1..10')
    return tuple((f'{number(table*i)} chia {number(table)} bằng {number(i)}.' if division else
                  f'{number(table)} nhân {number(i)} bằng {number(table*i)}.') for i in range(1,11))

def make_question(topic,index=0,limit=20):
    if topic not in TOPICS or type(limit) is not int or not 5<=limit<=100:raise ValueError('Invalid lesson bounds')
    a=2+index%max(1,min(7,limit//2-1));b=1+(index+1)%max(1,min(5,limit-a))
    total=a+b
    if topic=='count':
        a=min(a,limit-1);v=a+1
        return Question(f'Sau số {number(a)} là số mấy?',v,'Con đếm tiến thêm một bước nhé.',f'Sau {number(a)} là {number(v)}.')
    if topic=='recognition':
        return Question(f'Mình vừa đọc số {number(a)}. Con nhắc lại số đó nhé.',a,'Con có thể xin đọc lại câu hỏi.',f'Số vừa đọc là {number(a)}.')
    if topic=='compare':
        lo,hi=sorted((a,total))
        return Question(f'Giữa {number(lo)} và {number(hi)}, số nào lớn hơn?',hi,'Khi đếm tiến, số đứng sau lớn hơn.',f'{number(hi)} lớn hơn {number(lo)}.')
    if topic=='subtract':
        return Question(f'{number(total)} trừ {number(b)} bằng mấy?',a,'Con thử bớt từng đồ vật, rồi đếm phần còn lại.',f'{number(total)} trừ {number(b)} bằng {number(a)}.')
    if topic=='missing':
        return Question(f'{number(a)} cộng số nào bằng {number(total)}?',b,'Con đếm thêm từ số đầu đến số cuối, rồi đếm số bước.',f'{number(a)} cộng {number(b)} bằng {number(total)}.')
    if topic=='word':
        return Question(f'Có {number(a)} quả táo, thêm {number(b)} quả. Có tất cả bao nhiêu quả táo?',total,'Con gộp hai nhóm rồi đếm nhé.',f'{number(a)} cộng {number(b)} bằng {number(total)} quả táo.')
    if topic=='grouping':
        if limit<6:return Question('Bốn quả táo chia đều vào hai giỏ. Mỗi giỏ có mấy quả?',2,'Con đặt lần lượt một quả vào mỗi giỏ.', 'Mỗi giỏ có hai quả: hai cộng hai bằng bốn.')
        return Question('Sáu quả táo chia đều vào hai giỏ. Mỗi giỏ có mấy quả?',3,'Con đặt lần lượt một quả vào mỗi giỏ, rồi đếm một giỏ.', 'Mỗi giỏ có ba quả: ba cộng ba bằng sáu.')
    if topic=='repeated':
        if limit<6:return Question('Hai cộng hai bằng mấy?',4,'Con đếm hai nhóm, mỗi nhóm hai đồ vật.', 'Hai cộng hai bằng bốn.')
        return Question('Hai cộng hai cộng hai bằng mấy?',6,'Có ba nhóm, mỗi nhóm hai đồ vật. Con đếm từng nhóm nhé.', 'Hai cộng hai cộng hai bằng sáu.')
    return Question(f'{number(a)} cộng {number(b)} bằng mấy?',total,'Con đếm thêm từng bước từ số đầu nhé.',f'{number(a)} cộng {number(b)} bằng {number(total)}.')

# Written for this build; fictional, short, no scraped/copyrighted book text.
STORIES=(
    'Đây là chuyện tưởng tượng do meo meo viết: Giỏ lá của thỏ. Sáng nọ, thỏ mang một chiếc giỏ đi nhặt lá rụng trong vườn.',
    'Thỏ thấy sóc đang loay hoay với đống lá. Thỏ hỏi: Bạn có muốn cùng mình dọn vườn không? Sóc vui vẻ gật đầu.',
    'Hai bạn nhặt lá khô làm chỗ nghỉ cho bọ rùa, rồi rửa tay sạch. Thỏ nhận ra: hỏi ý bạn và cùng giúp nhau khiến việc nhỏ cũng vui. Hết chuyện.'
)
VOCAB_QUESTION=Question('Con vật nào kêu meo meo?', 'meo', 'Con vật có ria, thường thích nằm cuộn tròn.', 'Đó là con mèo.', 'animal')
STORY_QUESTION=Question('Trong chuyện, thỏ đã cùng con vật nào dọn vườn?', 'soc', 'Bạn ấy có chiếc đuôi xù và hay nhặt hạt.', 'Thỏ cùng sóc dọn vườn.', 'animal')
LETTER_QUESTION=Question('Đây là chữ a. Con nói: chữ a nhé.', 'a', 'Con nghe lại: a.', 'Chữ vừa học là a.', 'letter')
LETTER_QUESTIONS={'a':LETTER_QUESTION,
    'b':Question('Đây là chữ b, đọc là bờ. Con nhắc lại: bờ nhé.','b','Con nghe lại: bờ.','Chữ vừa học là b, đọc là bờ.','letter'),
    'c':Question('Đây là chữ c, đọc là cờ. Con nhắc lại: cờ nhé.','c','Con nghe lại: cờ.','Chữ vừa học là c, đọc là cờ.','letter')}
SYLLABLE_QUESTION=Question('Bờ ghép với a thành ba. Con nhắc lại tiếng ba nhé.', 'ba', 'Con nghe lại tiếng: ba.', 'Tiếng vừa học là ba.', 'syllable')
WORD_QUESTION=Question('Mình đọc từ mèo. Con nhắc lại từ mèo nhé.','meo','Con nghe lại: mèo.','Từ vừa đọc là mèo.','word')
SENTENCE_QUESTION=Question('Câu ngắn là: Bé tưới cây. Bé làm gì?', 'tuoi cay', 'Con nghe lại: Bé tưới cây.', 'Bé tưới cây.', 'comprehension')

def text_answer(q,text):
    cleaned=re.sub(r'\s+(?:ạ|nhé|thưa cô)[.!?]*$','',unicodedata.normalize('NFC',text).casefold())
    candidate=key(cleaned)
    if q.kind=='number':return answer_number(text)
    if q.kind!='letter':candidate=re.sub(r' (?:a|nhe|thua co)$','',candidate)
    if q.kind=='animal':
        candidate=re.sub(r'^(?:do la |la )?(?:con |chu )?','',candidate)
    elif q.kind=='letter':
        candidate=re.sub(r'^(?:chu|la chu) ','',candidate)
        candidate={'bo':'b','co':'c'}.get(candidate,candidate)
    elif q.kind=='word':candidate=re.sub(r'^(?:tu|la tu) ','',candidate)
    elif q.kind=='comprehension':candidate=re.sub(r'^(?:be|ban be) ','',candidate)
    return candidate

def conversation(text):
    q=key(text)
    if any(s in q for s in ('danh con','bi danh','bi thuong','chay mau','nguy hiem','muon chet','tu tu','khong muon song','so hai','so lam','bat nat','xam hai','giup khan cap','nghi bi mat','giu bi mat','dung noi voi bo me','dung ke voi bo me')):
        return 'Con hãy tìm bố mẹ hoặc một người lớn con tin cậy ngay nhé. Nếu chưa được giúp, hãy tìm người lớn khác. Con không cần giữ bí mật chuyện làm con lo hoặc bị đau.'
    if any(s in q for s in ('dia chi','so dien thoai','ten day du','ten con la','con hoc truong','nha con o','mat khau','ma pin','gui anh')):
        return 'Con giữ riêng tên đầy đủ, trường, địa chỉ, số điện thoại, ảnh và mã bí mật nhé. Mình không cần những thông tin đó để học.'
    if 'diem muoi' in q or 'diem 10' in q:return 'Con đã cố gắng học rồi. Con có thể kể với bố mẹ điều con vừa hiểu thêm nhé.'
    if 'meo' in q and 'keu' in q:return 'Mèo thường kêu meo meo. Mình nghe ở khoảng cách vừa phải, không trêu mèo nhé.'
    if 'mua' in q and ('tai sao' in q or 'vi sao' in q):return 'Hơi nước lên cao, gặp lạnh thành những giọt nước nhỏ trong mây. Khi giọt đủ lớn và nặng, chúng rơi xuống thành mưa.'
    if 'khong hieu bai' in q:return 'Chưa hiểu ngay cũng được. Mình chia bài thành bước nhỏ nhé. Con có thể nhờ thầy cô hoặc bố mẹ giúp thêm.'
    if any(s in q for s in ('buon','co don','lo lang','tuc gian','khoc')):return 'Cảm xúc của con đáng được lắng nghe. Con có thể thở nhẹ rồi nói với bố mẹ hoặc người lớn con tin cậy. Meo meo là phần mềm, không thay người lớn chăm sóc con.'
    if any(s in q for s in ('ban be','tinh ban','cung choi')):return 'Khi chơi cùng bạn, mình hỏi ý bạn, chờ đến lượt và nói lời lịch sự. Nếu có chuyện khó xử, con nhờ người lớn giúp nhé.'
    if any(s in q for s in ('gia dinh','bo me','ong ba')):return 'Mỗi gia đình có cách sinh hoạt riêng. Con có thể cùng người lớn chọn một việc nhỏ vừa sức để giúp nhé.'
    if any(s in q for s in ('truong','di hoc','lop hoc')):return 'Ở lớp, con có thể hỏi lại khi chưa hiểu và giơ tay xin đến lượt. Mình thử một câu học ngắn nhé.'
    if any(s in q for s in ('thich ve','so thich','choi do choi')):return 'Con có thể chọn vẽ, đọc hoặc chơi một lúc rồi nghỉ mắt. Không cần kể thông tin riêng để nói về sở thích nhé.'
    if any(s in q for s in ('cay','thien nhien')):return 'Cây cần nước, không khí và ánh sáng để lớn. Con nhờ người lớn chọn lượng nước phù hợp, tránh tưới quá nhiều nhé.'
    if any(s in q for s in ('rua tay','di ngu','thoi quen','suc khoe')):return 'Mình rửa tay sạch, nghỉ mắt và ngủ theo giờ gia đình đã chọn nhé. Nếu thấy không khỏe, con nói với người lớn.'
    if any(s in q for s in ('co la ai','ban la ai','co giao that')):return 'Meo meo là phần mềm hỗ trợ học bằng giọng nói, không phải cô giáo hay người thân thật của con.'
    return None
