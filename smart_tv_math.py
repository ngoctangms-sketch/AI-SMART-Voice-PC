"""Bounded Vietnamese arithmetic; Decimal + explicit grammar, never Python evaluation."""
from dataclasses import dataclass, field
from decimal import Decimal, DecimalException, localcontext, ROUND_HALF_EVEN
import re
import unicodedata

MAX_TEXT=320
MAX_TOKENS=128
MAX_DEPTH=12
MAX_VALUE=Decimal('1e18')
MAX_POWER=100


def fold(text):
    return ''.join(c for c in unicodedata.normalize('NFD',text.casefold())
                   if not unicodedata.combining(c)).replace('đ','d')


class MathError(ValueError):
    """Safe fixed Vietnamese diagnostics, never a raw expression/exception."""


@dataclass(frozen=True)
class MathAnswer:
    value: Decimal | None = field(default=None,repr=False)
    spoken: str = ''
    error: bool = False
    uses_previous: bool = False
    expression: str = field(default='',repr=False)


UNITS={'khong':0,'mot':1,'hai':2,'ba':3,'bon':4,'tu':4,'nam':5,'lam':5,'sau':6,'bay':7,'tam':8,'chin':9}
SCALES={'nghin':1000,'ngan':1000,'trieu':1000000,'ty':1000000000,'ti':1000000000}
NUMBER_WORDS=set(UNITS)|set(SCALES)|{'muoi','tram','linh','le'}
REFERENCES=r'(?:ket qua (?:do|vua roi)|so vua roi)'
CONTINUE=r'(?:(?:cong|tru|nhan|chia) tiep(?: voi| cho)?|chia cho|nhan voi)'
OPERATORS=(('can bac hai cua','sqrt'),('can bac 2 cua','sqrt'),('can bac hai','sqrt'),('can bac 2','sqrt'),('mo dau ngoac','('),('dong dau ngoac',')'),
           ('mo ngoac','('),('dong ngoac',')'),('phan tram cua','% *'),('phan tram','%'),
           ('dau nhan','*'),('dau cong','+'),('dau tru','-'),('dau chia','/'),
           ('luy thua','^'),('nhan voi','*'),('nhan cho','*'),('chia cho','/'),('cong voi','+'),('cong them','+'),
           ('tru di','-'),('cong','+'),('tru','-'),('nhan','*'),('chia','/'),('mu','^'),
           ('phay','.'),('am','-'),('lan','*'),('cua','*'),('of','*'))


def normalize_math_command(text):
    """Unicode/spacing only. Never remove a search verb, infer numbers or run code."""
    value=unicodedata.normalize('NFC',unicodedata.normalize('NFKC',text)).casefold()
    value=value.replace('−','-').replace('–','-').replace('✕','×').replace('✖','×')
    return re.sub(r'\s+',' ',value).strip()


def _strip(text):
    q=fold(normalize_math_command(text)).strip(' ,;:?!')
    # A comma between digits is a decimal separator; spoken punctuation is not.
    q=re.sub(r'(?<!\d),|,(?!\d)',' ',q)
    q=re.sub(r'\s+',' ',q).strip()
    for _ in range(5):
        updated=re.sub(r'^(?:hay|lam on|cho (?:anh|toi|em) (?:hoi|biet)|(?:anh|toi) hoi|giup (?:anh|toi)|'
                       r'tinh(?: toan)?(?: giup (?:anh|toi))?)[\s,:]+','',q)
        if updated==q:break
        q=updated.strip()
    for _ in range(3):
        updated=re.sub(r'\s+(?:giup (?:anh|toi)|cho (?:anh|toi)|nhe|nha|a|di|duoc khong)[.!?]*$','',q)
        if updated==q:break
        q=updated.strip()
    q=re.sub(r'\s+(?:bang bao nhieu|la bao nhieu|bang may|ket qua la gi|duoc bao nhieu)\s*[.!?]?$','',q)
    return q.strip().rstrip('.!?')


def is_math_intent(text):
    if not isinstance(text,str):return False
    raw=fold(normalize_math_command(text[:MAX_TEXT+64]))
    # Do not mistake "tình hình/tình trạng" for the calculator verb "tính".
    prefix=r'(?:(?:hay|lam on|giup anh|giup toi|cho anh hoi|cho toi hoi)\s+){0,3}'
    if re.match('^'+prefix+r'tinh (?:hinh|trang|cam|yeu|doan|thanh)\b',raw):return False
    if re.match('^'+prefix+r'tinh\b',raw):return True
    q=_strip(text[:MAX_TEXT+64])
    if re.match(r'^(?:can bac (?:hai|2)|sqrt|mo ngoac|cong them|tru di|nhan doi|chia doi|'+CONTINUE+'|'+REFERENCES+r')\b',q):return True
    begins=re.match(r'^(?:[\d(+\-√]|am\b|(?:'+ '|'.join(sorted(NUMBER_WORDS,key=len,reverse=True))+r')\b)',q)
    number_start=r'(?:\d|am\b|[(-]|(?:'+ '|'.join(sorted(NUMBER_WORDS,key=len,reverse=True))+r')\b)'
    if re.match(r'^(?:sin|cos|tan|log|giai thua)\s*\d',q):return True
    signal=(re.search(r'[+*/×÷%^]|\d\s*[-x]\s*\d',q)
            or re.search(r'\b(?:cong|tru|nhan|chia|mu|luy thua|lan|phan tram|phay|x|dau nhan|dau cong|dau tru|dau chia)\b(?:\s+(?:voi|cho|cua))?\s*(?:'+number_start+r'|$)',q))
    unsupported=re.search(r'\b(?:mod|giai thua|can bac ba)\b',q)
    return bool(begins and (signal or unsupported))


def _under_thousand(words):
    value=0
    if 'tram' in words:
        if len(words)<2 or words[1]!='tram' or words[0] not in UNITS:raise MathError('Số đọc chưa rõ. Anh nói lại bằng chữ số hoặc từng phép tính nhé.')
        value=UNITS[words[0]]*100
        words=words[2:]
        if words and words[0] in ('linh','le'):words=words[1:]
    if not words:return value
    if len(words)==1 and words[0] in UNITS:return value+UNITS[words[0]]
    if words[0]=='muoi' and len(words)<=2 and (len(words)==1 or words[1] in UNITS):return value+10+(UNITS[words[1]] if len(words)==2 else 0)
    if len(words) in (2,3) and words[0] in UNITS and UNITS[words[0]]>=2 and words[1]=='muoi' and (len(words)==2 or words[2] in UNITS):
        return value+UNITS[words[0]]*10+(UNITS[words[2]] if len(words)==3 else 0)
    raise MathError('Số đọc chưa rõ. Anh nói lại bằng chữ số hoặc từng phép tính nhé.')


def _spoken_integer(words):
    total=0;group=[];last_scale=10**12
    for word in words:
        if word in SCALES:
            scale=SCALES[word]
            if not group or scale>=last_scale:raise MathError('Thứ tự hàng nghìn, triệu hoặc tỷ chưa rõ.')
            total+=_under_thousand(group)*scale
            group=[];last_scale=scale
        else:group.append(word)
    return total+_under_thousand(group)


def _number(tokens):
    if tokens.count('.')>1:raise MathError('Số thập phân có nhiều dấu phẩy. Anh nói lại nhé.')
    def integer(part):
        if len(part)==1 and part[0].isdigit():return part[0]
        if part and all(word in NUMBER_WORDS for word in part):return str(_spoken_integer(part))
        raise MathError('Số chưa hợp lệ. Anh nói lại phép tính nhé.')
    if '.' in tokens:
        at=tokens.index('.')
        whole,tail=tokens[:at],tokens[at+1:]
        if not whole or not tail:raise MathError('Anh đọc đủ phần nguyên và phần sau dấu phẩy nhé.')
        if all(word in UNITS for word in tail):fraction=''.join(str(UNITS[word]) for word in tail)
        else:fraction=integer(tail)
        if len(fraction)>12:raise MathError('Chỉ hỗ trợ tối đa mười hai chữ số sau dấu phẩy.')
        literal=integer(whole)+'.'+fraction
    else:literal=integer(tokens)
    if len(literal.replace('.',''))>24:raise MathError('Số quá dài cho máy tính giọng nói.')
    return _bounded(Decimal(literal))


def _bounded(value):
    if not value.is_finite() or abs(value)>MAX_VALUE:raise MathError('Kết quả vượt giới hạn một tỷ tỷ. Anh dùng số nhỏ hơn nhé.')
    return value


def _tokenize(text,previous):
    q=_strip(text)
    if re.search(r'(?<![\d.])[1-9]\d{0,2}\.\d{3}(?![\d.])',q):
        raise MathError('Dấu chấm trong số này có thể là phân cách hàng nghìn. Anh đọc rõ nghìn hoặc phẩy nhé.')
    continuation=re.match(r'^('+CONTINUE+r')\s+',q)
    if continuation:
        operator={'cong':'+','tru':'-','nhan':'*','chia':'/'}[continuation[1].split()[0]]
        q='ans '+operator+' '+q[continuation.end():]
    uses_previous=bool(continuation) or bool(re.search(REFERENCES,q)) or bool(re.match(r'^(?:cong them|tru di|nhan doi|chia doi)\b',q))
    if re.fullmatch(r'(?:nhan doi|chia doi)(?:\s+(?:'+REFERENCES+r'))?',q):
        q='ans '+('*' if q.startswith('nhan') else '/')+' 2'
    else:
        if re.match(r'^(?:cong them|tru di)\b',q):q='ans '+q
        q=re.sub(REFERENCES,'ans',q)
    for phrase,operator in OPERATORS:
        q=re.sub(r'(?<!\w)'+re.escape(phrase)+r'(?!\w)',operator,q)
    q=q.replace('×','*').replace('÷','/').replace('√','sqrt').replace(',','.')
    q=re.sub(r'(?<=\d)x(?=\d)','*',q)
    q=re.sub(r'(?<!\w)x(?!\w)','*',q)
    raw=re.findall(r'\d+|[a-z]+|[^\s]',q)
    if len(raw)>MAX_TOKENS:raise MathError('Phép tính quá dài. Anh chia thành vài bước nhé.')
    if uses_previous and previous is None:raise MathError('Chưa có kết quả trước đó trong phiên này. Anh đọc phép tính đầy đủ nhé.')
    result=[];index=0;depth=0
    while index<len(raw):
        token=raw[index]
        if token.isdigit() or token in NUMBER_WORDS or token=='.':
            group=[]
            while index<len(raw) and (raw[index].isdigit() or raw[index] in NUMBER_WORDS or raw[index]=='.'):
                group.append(raw[index]);index+=1
            result.append(_number(group));continue
        if token=='ans':
            if previous is None:raise MathError('Chưa có kết quả trước đó trong phiên này.')
            result.append(_bounded(previous))
        elif token in ('+','-','*','/','^','%','(',')','sqrt'):
            if token=='(':
                depth+=1
                if depth>MAX_DEPTH:raise MathError('Có quá nhiều lớp ngoặc.')
            if token==')':depth-=1
            if depth<0:raise MathError('Ngoặc mở và đóng chưa khớp.')
            result.append(token)
        else:raise MathError('Phép tính chứa ký hiệu hoặc yêu cầu chưa được hỗ trợ.')
        index+=1
    if depth:raise MathError('Ngoặc mở và đóng chưa khớp.')
    return result,uses_previous


class _Parser:
    def __init__(self,tokens):self.tokens=tokens;self.at=0;self.depth=0
    def take(self,token):
        if self.at<len(self.tokens) and self.tokens[self.at]==token:self.at+=1;return True
        return False
    def expression(self):
        value=self.term()
        while self.at<len(self.tokens) and self.tokens[self.at] in ('+','-'):
            op=self.tokens[self.at];self.at+=1;other=self.term()
            value=_bounded(value+other if op=='+' else value-other)
        return value
    def term(self):
        value=self.unary()
        while self.at<len(self.tokens) and self.tokens[self.at] in ('*','/'):
            op=self.tokens[self.at];self.at+=1;other=self.unary()
            if op=='/' and other==0:raise MathError('Không thể chia cho số không.')
            value=_bounded(value*other if op=='*' else value/other)
        return value
    def unary(self):
        self.depth+=1
        if self.depth>MAX_DEPTH*3:raise MathError('Phép tính lồng quá sâu.')
        try:
            if self.take('+'):return self.unary()
            if self.take('-'):return _bounded(-self.unary())
            if self.take('sqrt'):
                value=self.unary()
                if value<0:raise MathError('Không lấy căn bậc hai của số âm trong phạm vi này.')
                return _bounded(value.sqrt())
            return self.power()
        finally:self.depth-=1
    def power(self):
        value=self.primary()
        if self.take('%'):value=_bounded(value/Decimal(100))
        if self.take('^'):
            exponent=self.unary()
            if exponent!=exponent.to_integral_value() or abs(exponent)>MAX_POWER:raise MathError('Số mũ phải là số nguyên từ âm một trăm đến một trăm.')
            if value==0 and exponent<=0:raise MathError('Không xác định được phép lũy thừa này.')
            value=_bounded(value**int(exponent))
        return value
    def primary(self):
        if self.take('('):
            value=self.expression()
            if not self.take(')'):raise MathError('Ngoặc mở và đóng chưa khớp.')
            return value
        if self.at<len(self.tokens) and isinstance(self.tokens[self.at],Decimal):
            value=self.tokens[self.at];self.at+=1;return value
        raise MathError('Phép tính thiếu số hoặc toán tử.')


def spoken_decimal(value):
    if value==0:return '0',False
    if abs(value)<Decimal('1e-12'):
        exponent=value.adjusted()
        coefficient=value.scaleb(-exponent)
        return (format(coefficient,'f').rstrip('0').rstrip('.')+' nhân 10 mũ '+str(exponent)).replace('-','âm ').replace('.',' phẩy '),False
    rounded=value.quantize(Decimal('1e-12'))
    display=format(rounded,'f').rstrip('0').rstrip('.')
    if display in ('-0',''):display='0'
    return display.replace('-','âm ').replace('.',' phẩy '),rounded!=value


def calculate(text,previous=None):
    if not is_math_intent(text):return None
    if len(text)>MAX_TEXT:return MathAnswer(spoken='Phép tính quá dài. Anh chia thành vài bước nhé.',error=True)
    if previous is not None and not isinstance(previous,Decimal):
        return MathAnswer(spoken='Ngữ cảnh phép tính không hợp lệ. Anh đọc phép tính đầy đủ nhé.',error=True)
    try:
        with localcontext() as context:
            context.prec=34;context.rounding=ROUND_HALF_EVEN;context.Emax=40;context.Emin=-1000
            tokens,uses_previous=_tokenize(text,previous)
            parser=_Parser(tokens)
            value=_bounded(parser.expression())
            if parser.at!=len(tokens):raise MathError('Phép tính còn thiếu toán tử hoặc có phần chưa rõ.')
            spoken,approximate=spoken_decimal(value)
            prefix='Kết quả xấp xỉ là ' if approximate else ('Kết quả mới là ' if uses_previous else 'Dạ anh, kết quả là ')
            expression=' '.join(format(token,'f') if isinstance(token,Decimal) else token for token in tokens)[:384]
            return MathAnswer(value,prefix+spoken+'.',False,uses_previous,expression)
    except MathError as exc:return MathAnswer(spoken=str(exc),error=True)
    except (DecimalException,ValueError,RecursionError,OverflowError,TypeError):
        return MathAnswer(spoken='Chưa tính được biểu thức này trong giới hạn an toàn. Anh nói lại từng bước nhé.',error=True)
