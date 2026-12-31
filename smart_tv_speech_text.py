"""Speech-only Vietnamese formatting. Never modifies commands, written logs or math state."""
from datetime import date
from decimal import Decimal, InvalidOperation
import re
import unicodedata

DIGITS=('không','một','hai','ba','bốn','năm','sáu','bảy','tám','chín')
SCALES=('','nghìn','triệu','tỷ','nghìn tỷ','triệu tỷ','tỷ tỷ','nghìn tỷ tỷ')
PRONUNCIATIONS={'ChatGPT':'chát gi pi ti','Gemini':'giê mi nai','CIMCO':'xim cô',
    'Siemens NX':'Xi men en ích','Visual Studio Code':'vi suồ studio cốt'}


def _triple(n,force=False):
    hundred,tail=divmod(n,100);tens,unit=divmod(tail,10);words=[]
    if hundred or force:words.extend((DIGITS[hundred],'trăm'))
    if tens>=2:words.extend((DIGITS[tens],'mươi'))
    elif tens==1:words.append('mười')
    elif unit and (hundred or force):words.append('linh')
    if unit:
        words.append('mốt' if unit==1 and tens>=2 else 'lăm' if unit==5 and tens else DIGITS[unit])
    return ' '.join(words)


def integer_words(value):
    text=str(value)
    if not re.fullmatch(r'-?\d{1,80}',text):raise ValueError('Bounded integer required')
    sign='âm ' if text.startswith('-') else '';digits=text.lstrip('-')
    if len(digits)>24 or (len(digits)>1 and digits.startswith('0')):
        return sign+' '.join(DIGITS[int(c)] for c in digits)
    n=int(digits)
    if n==0:return DIGITS[0]
    groups=[]
    while n:n,remainder=divmod(n,1000);groups.append(remainder)
    words=[]
    for index in range(len(groups)-1,-1,-1):
        group=groups[index]
        if group:words.append((_triple(group,force=bool(words) and group<100)+' '+SCALES[index]).strip())
    return sign+' '.join(words)


def number_words(value):
    q=value.replace('\u2212','-')
    if not re.fullmatch(r'-?\d{1,80}(?:[,.]\d{1,20})?',q):return value
    match=re.fullmatch(r'(-?\d+)[,.](\d+)',q)
    if match:return integer_words(match[1])+' phẩy '+' '.join(DIGITS[int(c)] for c in match[2])
    return integer_words(q)


class SpeechFormatter:
    def __init__(self,pronunciations=None):
        self.pronunciations=dict(PRONUNCIATIONS if pronunciations is None else pronunciations)

    def format(self,text):
        if not isinstance(text,str):raise ValueError('Speech must be text')
        value=unicodedata.normalize('NFC',text[:5000]).replace('−','-');saved=[]
        def protect(item):
            saved.append(item)
            # Private-use characters are inert to numeric/operator normalization.
            return chr(0xe000+len(saved)-1)
        value=re.sub(r'https?://\S+|\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b',lambda m:protect(m[0]),value,flags=re.I)
        names=sorted(self.pronunciations.items(),key=lambda item:-len(item[0]))
        if names:
            pattern='|'.join(r'(?P<N'+str(i)+r'>(?<!\w)'+re.escape(name)+r'(?!\w))' for i,(name,_) in enumerate(names))
            value=re.sub(pattern,lambda m:protect(names[int(m.lastgroup[1:])][1]),value,flags=re.I)
        def date_words(match):
            day,month,year=map(int,match.group(1,2,3))
            try:date(year,month,day)
            except ValueError:return protect(match[0])
            return 'ngày '+integer_words(day)+' tháng '+integer_words(month)+' năm '+integer_words(year)
        value=re.sub(r'(?:ngày\s+)?\b(\d{1,2})/(\d{1,2})/(\d{4})\b',date_words,value,flags=re.I)
        def time_words(match):
            hour,minute=map(int,match.group(1,2))
            if hour>23 or minute>59:return protect(match[0])
            return integer_words(hour)+' giờ'+(' '+integer_words(minute)+' phút' if minute else '')
        value=re.sub(r'\b(\d{1,2}):(\d{2})\b',time_words,value)
        # Explicit versions and document identifiers must not become thousands/decimals.
        def version_words(match):
            raw=match[0]
            if re.fullmatch(r'\d{1,3}(?:\.\d{3})+',raw):return raw
            return protect(' chấm '.join(' '.join(DIGITS[int(c)] for c in part) for part in raw.lstrip('vV').split('.')))
        value=re.sub(r'\b(?:[vV])?\d+(?:\.\d+){2,}\b',version_words,value)
        value=re.sub(r'(?<![\w.,])-?\d{1,3}(?:\.\d{3})+(?!\w|[.,]\d)',lambda m:integer_words(m[0].replace('.','')),value)
        value=re.sub(r'(?<![\w.,])-?\d+(?:[,.]\d+)?\s*%',lambda m:number_words(m[0].strip().rstrip('%').strip())+' phần trăm',value)
        # Minus next to a preceding operand is subtraction; a leading minus stays a sign.
        value=re.sub(r'(?<=\d)\s*[-−]\s*(?=\d)', ' trừ ',value)
        value=re.sub(r'(?<![\w.,])-?\d{1,80}(?:[,.]\d{1,20})?(?!\w|[.,]\d)',lambda m:number_words(m[0]),value)
        for symbol,spoken in (('*','nhân'),('×','nhân'),('÷','chia'),('/','chia'),('+','cộng'),('=','bằng'),('^','mũ')):
            value=value.replace(symbol,' '+spoken+' ')
        value=re.sub(r'[ \t]+',' ',value).strip()
        for index,original in enumerate(saved):value=value.replace(chr(0xe000+index),original)
        return value


def sentence_segments(text,maximum=180):
    if type(maximum) is not int or not 40<=maximum<=200:raise ValueError('Speech segment limit must be 40-200')
    result=[]
    for sentence in re.split(r'(?<=[.!?;])\s+|\n+',text.strip()):
        if not sentence:continue
        if len(sentence)<=maximum:result.append(sentence);continue
        # Prefer a clause boundary. Only a long clause needs a final word-boundary split.
        pending=''
        for clause in re.split(r'(?<=[,:;])\s+',sentence):
            if pending and len(pending+' '+clause)<=maximum:pending+=' '+clause;continue
            if pending:result.append(pending);pending=''
            if len(clause)<=maximum:pending=clause;continue
            words=''
            for word in clause.split():
                if words and len(words+' '+word)>maximum:result.append(words);words=''
                while len(word)>maximum:
                    if words:result.append(words);words=''
                    result.append(word[:maximum]);word=word[maximum:]
                words=(words+' '+word).strip()
            pending=words
        if pending:result.append(pending)
    return result
