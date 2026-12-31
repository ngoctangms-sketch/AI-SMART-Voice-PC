"""Explicit providers. No downloads, credential discovery or network on import."""
import http.client
import json
import os
import re
import ssl
import threading
import time
from urllib.parse import urlsplit


class ProviderError(RuntimeError):pass
class ProviderCancelled(ProviderError):pass


def _guard(cancel,deadline):
    if cancel is not None and cancel.is_set():raise ProviderCancelled('Yêu cầu đã được hủy.')
    if time.monotonic()>=deadline:raise ProviderError('Dịch vụ hội thoại phản hồi quá chậm.')


class JsonTransport:
    def post(self,url,payload,*,headers=None,cancel=None,deadline):
        parsed=urlsplit(url)
        allowed=((parsed.scheme=='http' and parsed.hostname=='127.0.0.1' and parsed.port==11434)
                 or (parsed.scheme=='https' and parsed.hostname=='generativelanguage.googleapis.com' and parsed.port in (None,443)))
        if not allowed or parsed.username or parsed.password or parsed.fragment:raise ProviderError('Địa chỉ dịch vụ chưa được cho phép.')
        data=json.dumps(payload,ensure_ascii=False).encode('utf-8')
        if len(data)>65536:raise ProviderError('Nội dung hội thoại vượt giới hạn.')
        _guard(cancel,deadline)
        timeout=max(.01,min(8,deadline-time.monotonic()))
        connection=(http.client.HTTPSConnection(parsed.hostname,timeout=timeout,context=ssl.create_default_context())
                    if parsed.scheme=='https' else http.client.HTTPConnection(parsed.hostname,parsed.port,timeout=timeout))
        response=None
        try:
            connection.connect()
            sock=connection.sock
            _guard(cancel,deadline)
            sock.settimeout(max(.01,min(8,deadline-time.monotonic())))
            connection.request('POST',parsed.path,body=data,headers={'Content-Type':'application/json',**(headers or {})})
            response=connection.getresponse()
            if not 200<=response.status<300:raise ProviderError('Dịch vụ hội thoại từ chối yêu cầu hoặc chưa sẵn sàng.')
            if response.getheader('Content-Type','').split(';')[0].strip()!='application/json':raise ProviderError('Dịch vụ trả dữ liệu không hợp lệ.')
            chunks=[];size=0
            while True:
                _guard(cancel,deadline)
                sock.settimeout(max(.01,min(8,deadline-time.monotonic())))
                chunk=response.read1(4096)
                if not chunk:break
                size+=len(chunk)
                if size>131072:raise ProviderError('Phản hồi hội thoại quá dài.')
                chunks.append(chunk)
            _guard(cancel,deadline)
            result=json.loads(b''.join(chunks))
            if not isinstance(result,dict):raise ValueError()
            return result
        except ProviderError:raise
        except (OSError,http.client.HTTPException,ValueError,UnicodeError):
            raise ProviderError('Không kết nối được dịch vụ hội thoại hoặc dữ liệu không hợp lệ.') from None
        finally:
            if response is not None:response.close()
            connection.close()


def topic_for(text):
    from smart_tv_math import fold
    q=fold(text)
    if any(word in q for word in ('tieng anh','tu vung','ngu phap','phat am')) or q.strip()=='chao hoi':return 'english'
    if re.search(r'\b(?:chao|xin chao|buoi sang|buoi toi)\b',q):return 'greeting'
    if re.search(r'\bai\b',q) and any(w in q for w in ('hoat dong','giai thich','tri tue')):return 'ai'
    if any(w in q for w in ('cau chuyen','ke chuyen')):return 'story'
    if any(w in q for w in ('hoi met','dang met','buon','cang thang')):return 'wellbeing'
    if any(w in q for w in ('ke hoach','cong viec','lich hoc')):return 'planning'
    return ''


class LimitedOfflineProvider:
    kind='LIMITED_OFFLINE'
    general_available=False
    reason='Chưa có mô hình hội thoại tổng quát được cấu hình.'
    def generate(self,text,history=(),*,cancel=None,deadline,topic=''):
        _guard(cancel,deadline)
        topic=topic_for(text) or topic
        responses={
            'greeting':'Chào anh, meo meo đang nghe. Anh muốn tính toán, học tiếng Anh hay lên kế hoạch?',
            'english':'Mình bắt đầu với mười phút nhé: học ba từ mới, đặt mỗi từ một câu, rồi đọc lại thành tiếng. Anh muốn luyện chào hỏi hay từ vựng công việc?',
            'ai':'AI học các mẫu từ dữ liệu để đưa ra dự đoán hoặc tạo câu trả lời. Mô hình ngôn ngữ dự đoán phần tiếp theo của văn bản, nên có thể sai và cần kiểm chứng thông tin.',
            'story':'Có một người trồng cây mỗi sáng. Ban đầu khu vườn chỉ có một mầm nhỏ. Anh chăm đều đặn, và một ngày bóng cây đủ rộng cho cả nhà nghỉ mát. Những việc nhỏ làm đều có thể tạo thay đổi lớn.',
            'wellbeing':'Nghe anh nói vậy, mình có thể tạm nghỉ và giảm bớt việc trước mắt. Anh muốn trò chuyện một chút hay cùng chọn một việc nhẹ để làm?',
            'planning':'Anh chọn ba việc quan trọng hôm nay nhé. Làm việc cần tập trung nhất trước, chia mỗi việc thành bước nhỏ và chừa thời gian nghỉ. Anh muốn bắt đầu với việc nào?',
        }
        return responses.get(topic,'Hiện meo meo chỉ có hội thoại offline giới hạn, chưa có AI tổng quát. Anh có thể hỏi phép tính, học tiếng Anh hoặc lập kế hoạch ngắn.')


class OllamaProvider:
    kind='LOCAL'
    general_available=True
    reason='Mô hình cục bộ phải có sẵn; không tự tải.'
    def __init__(self,model,transport=None):
        if not isinstance(model,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,100}',model) or 'cloud' in model.casefold():raise ProviderError('Chưa có tên mô hình cục bộ phù hợp.')
        self.model=model;self.transport=transport or JsonTransport()
    def generate(self,text,history=(),*,cancel=None,deadline,topic=''):
        _guard(cancel,deadline)
        metadata=self.transport.post('http://127.0.0.1:11434/api/show',{'model':self.model},cancel=cancel,deadline=deadline)
        if metadata.get('remote_host') or metadata.get('remote_model') or not isinstance(metadata.get('details'),dict) or metadata['details'].get('format')!='gguf':
            raise ProviderError('Chưa xác minh được mô hình chạy cục bộ; không chuyển hội thoại lên cloud.')
        messages=[{'role':'system','content':'Bạn là meo meo. Trả lời tiếng Việt ngắn gọn. Không có quyền chạy lệnh, gửi tin hoặc điều khiển máy tính. Không bịa ký ức.'}]
        messages.extend({'role':role,'content':body} for role,body in history[-8:] if role in ('user','assistant'))
        messages.append({'role':'user','content':text[:1200]})
        data=self.transport.post('http://127.0.0.1:11434/api/chat',{'model':self.model,'messages':messages,'stream':False,'options':{'num_predict':220}},cancel=cancel,deadline=deadline)
        _guard(cancel,deadline)
        response=data.get('message',{})
        if not isinstance(response,dict) or response.get('tool_calls') or not isinstance(response.get('content'),str) or not response['content'].strip():raise ProviderError('Mô hình chưa trả về câu trả lời hợp lệ.')
        return response['content'].strip()[:1200]


class GeminiProvider:
    kind='EXTERNAL'
    general_available=True
    reason='Chỉ hoạt động khi chủ máy tự cấu hình và cho phép gửi văn bản.'
    def __init__(self,model,key,*,text_consent=False,history_consent=False,usage_authorized=False,transport=None):
        if text_consent is not True or usage_authorized is not True:raise ProviderError('Chưa được cho phép gửi văn bản đến dịch vụ bên ngoài.')
        if not isinstance(model,str) or not re.fullmatch(r'gemini-[A-Za-z0-9._-]{1,75}',model) or not isinstance(key,str) or not key.strip():raise ProviderError('Chưa cấu hình mô hình và API key của chủ máy.')
        self.model=model;self._key=key;self.history_consent=history_consent is True;self.transport=transport or JsonTransport()
    def generate(self,text,history=(),*,cancel=None,deadline,topic=''):
        _guard(cancel,deadline)
        contents=[]
        if self.history_consent:
            contents.extend({'role':'model' if role=='assistant' else 'user','parts':[{'text':body[:1200]}]} for role,body in history[-8:] if role in ('user','assistant'))
        contents.append({'role':'user','parts':[{'text':text[:1200]}]})
        data=self.transport.post('https://generativelanguage.googleapis.com/v1beta/models/'+self.model+':generateContent',
            {'contents':contents,'systemInstruction':{'parts':[{'text':'Bạn là meo meo. Trả lời tiếng Việt ngắn gọn, không bịa ký ức. Không được chạy lệnh hoặc điều khiển máy tính.'}]},'generationConfig':{'maxOutputTokens':220}},
            headers={'x-goog-api-key':self._key},cancel=cancel,deadline=deadline)
        _guard(cancel,deadline)
        try:parts=data['candidates'][0]['content']['parts']
        except (KeyError,IndexError,TypeError):raise ProviderError('Dịch vụ chưa trả về câu trả lời hợp lệ.') from None
        if not isinstance(parts,list):raise ProviderError('Dịch vụ chưa trả về văn bản hợp lệ.')
        answer=' '.join(part['text'] for part in parts if isinstance(part,dict) and isinstance(part.get('text'),str) and not part.get('thought'))
        if not answer.strip():raise ProviderError('Dịch vụ chưa trả về văn bản hợp lệ.')
        return answer.strip()[:1200]


def make_provider(config,*,transport=None):
    selected=config.get('conversation_provider','offline')
    try:
        if selected in ('ollama','auto') and config.get('conversation_local_model'):
            return OllamaProvider(config['conversation_local_model'],transport)
        if selected=='gemini' and config.get('conversation_external_text_consent') is True and config.get('conversation_external_usage_authorized') is True:
            return GeminiProvider(config.get('conversation_gemini_model',''),os.environ.get('GEMINI_API_KEY',''),
                text_consent=True,usage_authorized=True,history_consent=config.get('conversation_external_history_consent') is True,transport=transport)
    except ProviderError:pass
    return LimitedOfflineProvider()
