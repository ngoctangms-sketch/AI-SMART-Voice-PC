"""Voice metadata, provider capabilities and explicit audition approval; no credentials."""
from dataclasses import asdict,dataclass,replace
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from smart_tv_speech_text import PRONUNCIATIONS


@dataclass(frozen=True)
class ProviderCapabilities:
    synthesis_rate: bool = False
    per_player_volume: bool = True
    ssml: bool = False
    network: bool = True
    implemented: bool = True


@dataclass(frozen=True)
class VoiceProfile:
    id: str
    provider: str
    voice_id: str
    language: str
    gender: str
    accent: str
    audio_format: str
    capabilities: ProviderCapabilities
    documented_source: str
    setup_requirement: str = ''


MICROSOFT_VOICES='https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support'
FPT_VOICES='https://docs.fpt.ai/docs/en/speech/api/text-to-speech.html'
PROFILES={
    'legacy-edge':VoiceProfile('legacy-edge','edge','vi-VN-HoaiMyNeural','vi-VN','Female','NOT_VERIFIED','mp3',ProviderCapabilities(True),MICROSOFT_VOICES),
    'edge-hoaimy':VoiceProfile('edge-hoaimy','edge','vi-VN-HoaiMyNeural','vi-VN','Female','NOT_VERIFIED','mp3',ProviderCapabilities(True),MICROSOFT_VOICES),
    'google-vi':VoiceProfile('google-vi','google','vi','vi','NOT_VERIFIED','NOT_VERIFIED','mp3',ProviderCapabilities(),'',
        'Existing owner-authorized fallback, no documented accent/gender identity or service guarantee.'),
    'fpt-banmai':VoiceProfile('fpt-banmai','fpt','banmai','vi-VN','Female','Northern','mp3',ProviderCapabilities(True,implemented=False),FPT_VOICES,
        'Needs owner consent for provider/account/quota, FPT API key and a separately reviewed adapter; not configured or called.'),
    'fpt-thuminh':VoiceProfile('fpt-thuminh','fpt','thuminh','vi-VN','Female','Northern','mp3',ProviderCapabilities(True,implemented=False),FPT_VOICES,
        'Needs owner consent for provider/account/quota, FPT API key and a separately reviewed adapter; not configured or called.'),
}
SPEEDS={'slow':'-10%','normal':'+0%','fast':'+10%'}
PREVIEW_TEXTS=(
    'Xin chào anh, em là meo meo. Em đã sẵn sàng hỗ trợ anh.',
    'Anh muốn em mở YouTube, Visual Studio Code hay CIMCO?',
    'Năm mươi nhân bốn bằng hai trăm.',
)


def defaults():
    return {'schema':1,'selected_profile':'legacy-edge','speed':'normal','gain':1.0,
        'maximum_response_seconds':300,'pronunciations':dict(PRONUNCIATIONS),'owner_approval':None,'previous':None}


def validate_settings(data,*,allow_previous=True):
    required=set(defaults())
    if not isinstance(data,dict) or set(data)!=required or data.get('schema')!=1:raise ValueError('Invalid voice settings schema')
    profile=PROFILES.get(data['selected_profile'])
    if profile is None or not profile.capabilities.implemented:raise ValueError('Profile needs owner setup; not selectable')
    if data['speed'] not in SPEEDS or (data['speed']!='normal' and not profile.capabilities.synthesis_rate):raise ValueError('Speed not supported by selected provider')
    if type(data['gain']) not in (int,float) or not 0<=data['gain']<=1:raise ValueError('Per-player gain must be between 0 and 1')
    if type(data['maximum_response_seconds']) not in (int,float) or not 5<=data['maximum_response_seconds']<=300:raise ValueError('Bounded response duration required')
    dictionary=data['pronunciations']
    if not isinstance(dictionary,dict) or len(dictionary)>40:raise ValueError('Invalid speech dictionary')
    for name,value in dictionary.items():
        if not isinstance(name,str) or not isinstance(value,str) or not 1<=len(name)<=80 or not 1<=len(value)<=100 or any(ord(c)<32 or c in '<>{}' for c in name+value):raise ValueError('Invalid pronunciation')
    approval=data['owner_approval']
    if approval is not None:
        if not isinstance(approval,dict) or set(approval)!={'profile','receipt_id','audio_sha256','approved_at_utc','heard_and_approved'} or approval['profile']!=data['selected_profile'] or approval['heard_and_approved'] is not True or not re.fullmatch(r'[0-9a-f]{64}',str(approval['audio_sha256'])) or not re.fullmatch(r'[a-f0-9]{24}',str(approval['receipt_id'])):
            raise ValueError('Invalid owner approval')
    if data['selected_profile']!='legacy-edge' and approval is None:raise ValueError('New default requires an audition approval')
    previous=data['previous']
    if previous is not None:
        if not allow_previous:raise ValueError('Nested rollback is not allowed')
        validate_settings(previous,allow_previous=False)
    return data


def atomic_write(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():shutil.copy2(path,path.with_name(path.name+'.'+str(time.time_ns())+'.bak'))
    fd,name=tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            json.dump(data,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


class VoiceSelectionManager:
    def __init__(self,path,legacy_voice='vi-VN-HoaiMyNeural',google_authorized=False):
        self.path=Path(path);self.lock=threading.RLock();self.data=defaults();self.load_error=False
        self.legacy_voice=legacy_voice;self.google_authorized=google_authorized is True
        self.health={};self.health_observed_at_utc=None;self.last_preview=None
        if self.path.exists():
            try:
                if self.path.stat().st_size>65536:raise ValueError('Voice config too large')
                self.data=validate_settings(json.loads(self.path.read_text(encoding='utf-8')))
            except (OSError,ValueError,TypeError):
                self.load_error=True
                print('[G4.8/Voice]: Cấu hình không hợp lệ; giữ file và dùng giọng G4.7, không tự đổi provider.')
        # Display only recent non-sensitive probe observations; no hidden network probe.
        probe_path=self.path.with_name('G48_VOICE_PROBE.json')
        try:
            if probe_path.stat().st_size<=65536:
                probe=json.loads(probe_path.read_text(encoding='utf-8'))
                timestamp=datetime.fromisoformat(probe['checked_at_utc'])
                age=(datetime.now(timezone.utc)-timestamp).total_seconds()
                if 0<=age<=300:
                    for sample in probe.get('samples',[])[:3]:
                        for provider,status in sample.get('health',{}).items():self.record_health(provider,status)
                    self.health_observed_at_utc=timestamp.isoformat()
        except (OSError,ValueError,TypeError,KeyError,AttributeError):pass

    @property
    def profile(self):return self.get_profile(self.data['selected_profile'])

    def get_profile(self,identifier):
        profile=PROFILES[identifier]
        if identifier=='legacy-edge':
            return replace(profile,voice_id=self.legacy_voice,gender='Female' if self.legacy_voice=='vi-VN-HoaiMyNeural' else 'NOT_VERIFIED')
        return profile

    def catalog(self):
        result=[]
        for original in PROFILES.values():
            profile=self.get_profile(original.id)
            row=asdict(profile)
            row['configured_speed']=self.data['speed'] if profile.id==self.profile.id else 'normal'
            row['gain']=self.data['gain']
            row['auditioned_and_approved']=bool(self.data['owner_approval'] and self.data['owner_approval']['profile']==profile.id)
            row['availability']=('REQUIRES_OWNER_SETUP' if not profile.capabilities.implemented else
                'NOT_AUTHORIZED' if profile.provider=='google' and not self.google_authorized else self.health.get(profile.provider,'NOT_VERIFIED'))
            row['availability_observed_at_utc']=self.health_observed_at_utc
            result.append(row)
        return result

    def save(self,data):
        with self.lock:
            if self.load_error:raise ValueError('Repair invalid voice config before saving')
            validate_settings(data);atomic_write(self.path,data);self.data=data

    def record_health(self,provider,status):
        if provider not in {'edge','google','sapi'} or status not in {'AVAILABLE','BLOCKED','ERROR','NOT_VERIFIED'}:raise ValueError('Invalid TTS health')
        with self.lock:
            self.health[provider]=status;self.health_observed_at_utc=datetime.now(timezone.utc).isoformat()

    def set_speed(self,speed,actual_provider=None):
        if speed not in SPEEDS:raise ValueError('Invalid speech speed')
        if speed!='normal' and (actual_provider=='google' or not self.profile.capabilities.synthesis_rate):return False
        data=dict(self.data,speed=speed);self.save(data);return True

    def rollback(self):
        data=self.data['previous'] or defaults()
        self.save(dict(data,previous=None))

    def approve(self,receipt,*,heard_and_approved=False):
        if not heard_and_approved:raise ValueError('Owner must listen and explicitly approve')
        identifier=receipt.get('actual_profile')
        profile=self.get_profile(identifier) if identifier in PROFILES else None
        if profile is None or not profile.capabilities.implemented or receipt.get('synthesis_status')!='SYNTHESIS_SUCCESS':raise ValueError('No verified audio/profile to approve')
        if profile.provider=='google' and not self.google_authorized:raise ValueError('Provider not authorized')
        if receipt.get('actual_voice_id')!=profile.voice_id:raise ValueError('Voice identity mismatch')
        speed=receipt.get('speed','normal')
        approval={'profile':profile.id,'receipt_id':receipt['id'],'audio_sha256':receipt['audio_sha256'],
                  'approved_at_utc':datetime.now(timezone.utc).isoformat(),'heard_and_approved':True}
        data=dict(self.data,selected_profile=profile.id,speed=speed,owner_approval=approval,
                  previous=dict(self.data,previous=None))
        self.save(data)


def parse_voice_setting(text):
    from smart_tv_web import folded
    q=re.sub(r'\s+',' ',folded(text)).strip(' .,!?:;') if isinstance(text,str) else ''
    return {'noi cham lai':'slow','noi nhanh hon':'fast','noi binh thuong':'normal',
            'thu giong moi':'preview','quay ve giong cu':'rollback'}.get(q)
