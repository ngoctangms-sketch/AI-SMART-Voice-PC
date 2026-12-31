"""RAM-only information entities, shared by the authorized conversation session."""
from dataclasses import dataclass, field
import re
from smart_tv_math import fold


@dataclass(frozen=True)
class InformationTurn:
    query: str = field(default='',repr=False)
    topic: str = ''
    prompt: str = ''


def key(text):return re.sub(r'\s+',' ',fold(text)).strip().rstrip('.!?')


REFERENCE=re.compile(r'^(?:(?:the|vay|con)\s+)*(?:ngay mai|chieu nay|chieu mai|toi nay|sang mai|hom nay|'
                     r'con cai do|cai do|giai thich them|giai thich ky hon|noi ro hon|noi them|chi tiet hon|tiep tuc)(?:\b|$)')


def location_in(text):
    # No IP/GPS inference, URLs, digits, executable fragments or arbitrary commands.
    original=re.sub(r'\s+',' ',text).strip().rstrip('.!?')
    match=re.search(r'(?:^|\s)(?:ở|tại|o|tai)\s+(.+?)(?=\s+(?:hôm nay|ngày mai|chiều nay|chiều mai|tối nay|sáng mai|hom nay|ngay mai)\b|$)',original,re.I)
    if not match:return ''
    value=re.sub(r'\s+(?:thì sao|thế nào|nhé|vậy)$','',match[1].strip(' ,'),flags=re.I).strip(' ,')
    if not 2<=len(value)<=80 or not all(c.isalpha() or c in ' -' for c in value):return ''
    return value


class InformationContext:
    def reset_information(self):
        self.entities={}
        self.information_topic=''
        self.information_query=''
        self.pending_information=''

    def continuation(self,text):
        with self._lock:
            self._expire()
            return (self.state.value!='IDLE' and bool(self.topic)
                    and key(text) in {'tiep tuc','con cai do','giai thich them','giai thich ky hon','noi ro hon','noi them','chi tiet hon'})

    def information_followup(self,text):
        with self._lock:
            self._expire()
            return (self.state.value!='IDLE' and bool(self.information_topic)
                    and (bool(REFERENCE.match(key(text)))
                         or (self.information_topic=='weather' and bool(location_in(text)))))

    def information_turn(self,text,topic=None,*,wake_authorized=False,default_location=None):
        from smart_tv_conversation import ConversationState,is_consequential
        with self._lock:
            self._expire()
            if is_consequential(text) and not self.continuation(text):return None
            if wake_authorized:self.activate()
            elif not self.active:return None
            if topic not in {'weather','gold','news','search'}:
                if not self.information_followup(text):return None
                topic=self.information_topic
            if topic!=self.information_topic:
                self.reset_information()
            if self.topic!=topic:
                self.history.clear();self.last_result=None
            q=key(text)
            query=text
            if topic=='weather':
                city=location_in(text)
                if city:self.entities['weather_location']=city
                if 'weather_location' not in self.entities and isinstance(default_location,dict):
                    name=default_location.get('name')
                    if isinstance(name,str) and name.strip():self.entities['weather_location']=name[:80]
                city=self.entities.get('weather_location','')
                if not city:
                    self.pending_information='weather_location'
                    self.information_query=text[:320]
                    prompt='Anh muốn xem thời tiết ở tỉnh hoặc thành phố nào?'
                    self.information_topic=self.topic=topic
                    self.state=ConversationState.LISTENING
                    self._record(text,prompt)
                    return InformationTurn(topic=topic,prompt=prompt)
                period=next((spoken for token,spoken in (
                    ('chieu mai','chiều mai'),('sang mai','sáng mai'),('ngay mai','ngày mai'),
                    ('chieu nay','chiều nay'),('toi nay','tối nay'),('hom nay','hôm nay')) if token in q),'')
                if not period and self.pending_information:
                    old=key(self.information_query)
                    period='ngày mai' if 'mai' in old else 'hôm nay'
                if not period and REFERENCE.match(q):period=self.entities.get('weather_period','hôm nay')
                self.entities['weather_period']=period or 'hôm nay'
                query='thời tiết ở '+city+' '+self.entities['weather_period']
            elif REFERENCE.match(q) and self.information_query:
                query=self.information_query if topic=='news' else (self.information_query+'; '+text)[:600]
            self.pending_information=''
            self.information_topic=self.topic=topic
            self.information_query=query[:600]
            self.state=ConversationState.LISTENING
            self.expires=min(self.clock()+self.window,self.total_expires)
            return InformationTurn(query=query,topic=topic)

    def information_completed(self,query,answer):
        with self._lock:
            self._expire()
            if self.active and query==self.information_query:
                self._record(query,answer)
