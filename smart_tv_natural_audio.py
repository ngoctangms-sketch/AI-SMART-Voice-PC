"""Natural voice layer on the proven SpeechOutput queue/cancel/echo/player pipeline."""
import asyncio
from dataclasses import asdict
import json
import os
from pathlib import Path
import secrets
import time

from smart_tv_audio import SpeechOutput,valid_mp3
from smart_tv_speech_text import SpeechFormatter,sentence_segments
from smart_tv_voice_profiles import PROFILES,SPEEDS,PREVIEW_TEXTS,VoiceSelectionManager,atomic_write


class NaturalSpeechOutput(SpeechOutput):
    def __init__(self,manager):
        self.manager=manager;self._last_queued=None;self._last_acknowledged_at=0.;self.last_fallback_provider=None
        super().__init__(manager.legacy_voice,google_fallback_enabled=manager.google_authorized)

    def say(self,text):
        with self.lock:
            signature=(self.generation,str(text))
            if self.busy and self._last_queued and self._last_queued[0]==signature and time.monotonic()-self._last_queued[1]<2.5:
                return False
            accepted=super().say(text)
            if accepted:self._last_queued=(signature,time.monotonic())
            return accepted

    @staticmethod
    def _segments(text,maximum=180):return sentence_segments(text,maximum)

    def _edge_communicate(self,text):
        import edge_tts
        # Supported synthesis rate only; no pitch/emotion processing or custom SSML.
        return edge_tts.Communicate(text,self.voice,rate=SPEEDS[self.manager.data['speed']])

    # G4.9.6: Edge (HoaiMy) và Google cùng tạo giọng; HoaiMy được ưu tiên nếu kịp.
    RACE_ENABLED=True
    EDGE_GRACE_SECONDS=1.2

    def _record_failure(self,provider,exc):
        self.manager.record_health(provider,'BLOCKED' if getattr(exc,'status',getattr(exc,'code',None)) in (401,403,429) else 'ERROR')

    async def _provider_audio(self,provider,text,path,generation):
        if provider=='edge':await self._synthesize_edge(text,path,generation)
        else:await self._synthesize_google(text,path,generation)
        if generation!=self.generation:raise asyncio.CancelledError()
        data=Path(path).read_bytes()
        if not valid_mp3(data):raise ValueError('Provider did not return valid MP3')
        return data

    async def _race(self,text,filename,generation):
        """Trả (provider, mp3). Chờ HoaiMy tối đa EDGE_GRACE_SECONDS, sau đó lấy giọng hợp lệ xong trước.

        Một bên lỗi thì chờ bên kia; cả hai lỗi thì báo lỗi của Google (đường dự phòng cuối)."""
        started=time.monotonic()
        tasks={provider:asyncio.create_task(self._provider_audio(provider,text,filename+'.'+provider,generation))
               for provider in ('edge','google')}
        errors={}
        try:
            await asyncio.wait({tasks['edge']},timeout=self.EDGE_GRACE_SECONDS)
            while True:
                for provider in ('edge','google'):  # cả hai đã xong: HoaiMy thắng
                    task=tasks[provider]
                    if not task.done() or provider in errors:continue
                    if task.cancelled():raise asyncio.CancelledError()
                    if task.exception() is None:
                        data=task.result();os.replace(filename+'.'+provider,filename)
                        if 'edge' in errors:self._record_failure('edge',errors['edge'])
                        self.manager.record_health(provider,'AVAILABLE')
                        reason='' if provider=='edge' else (' (Edge lỗi)' if 'edge' in errors else ' (Edge chưa kịp)')
                        print(f"[TTS/Song song]: {'HoaiMy (Edge)' if provider=='edge' else 'Google'} sau {(time.monotonic()-started)*1000:.0f}ms{reason}.")
                        return provider,data
                    errors[provider]=task.exception()
                if len(errors)==2:
                    self._record_failure('edge',errors['edge']);self._record_failure('google',errors['google'])
                    raise errors['google']
                if generation!=self.generation:raise asyncio.CancelledError()
                await asyncio.wait([t for p,t in tasks.items() if p not in errors],return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks.values():
                if not task.done():task.cancel()
            await asyncio.gather(*tasks.values(),return_exceptions=True)

    async def _synthesize(self,text,filename,generation):
        if generation!=self.generation:raise asyncio.CancelledError()
        profile=self.manager.profile
        self.voice=self.manager.legacy_voice if profile.id=='legacy-edge' or profile.provider=='google' else profile.voice_id
        self.synthesis_status='GENERATING'
        order=('google','edge') if profile.provider=='google' else ('edge','google')
        last_error=RuntimeError('No authorized Vietnamese network voice available')
        race=(self.RACE_ENABLED and order==('edge','google') and self.google_fallback_enabled
              and time.monotonic()>=self.edge_unavailable_until)
        try:
            if race:
                actual,data=await self._race(text,filename,generation)
            else:
                # Đường cũ, tuần tự: chọn Google, Edge đang bị khóa, hoặc chưa cho phép Google.
                for provider in order:
                    if generation!=self.generation:raise asyncio.CancelledError()
                    if provider=='google' and not self.google_fallback_enabled:continue
                    if provider=='edge' and time.monotonic()<self.edge_unavailable_until:
                        self.manager.record_health('edge','BLOCKED');continue
                    try:
                        data=await self._provider_audio(provider,text,filename,generation)
                        actual=provider;self.manager.record_health(provider,'AVAILABLE');break
                    except asyncio.CancelledError:raise
                    except Exception as exc:
                        last_error=exc;self._record_failure(provider,exc)
                else:raise last_error
        except asyncio.CancelledError:
            self.synthesis_status='CANCELLED';raise
        except Exception:
            self.synthesis_status='ERROR';self.last_error_category='TTS_NETWORK';raise
        actual_profile=('google-vi' if actual=='google' else 'edge-hoaimy' if self.voice=='vi-VN-HoaiMyNeural' else 'legacy-edge')
        self.last_synthesis={'provider':'Google Translate TTS (vi)' if actual=='google' else 'Edge TTS',
            'voice_id':'vi' if actual=='google' else self.voice,'actual_profile':actual_profile,
            'requested_profile':profile.id,'requested_speed':self.manager.data['speed'],
            'actual_speed':'normal' if actual=='google' else self.manager.data['speed'],
            'bytes':len(data),'valid_mp3':True,'status':'SYNTHESIS_SUCCESS',
            'northern_female_voice':'NOT_VERIFIED','speaker_output_verified':False}
        self.synthesis_status='PASS'

    async def _speak_segments(self,text,directory,generation,remaining):
        import re
        spoken=SpeechFormatter(self.manager.data['pronunciations']).format(text)
        self.last_fallback_provider=None
        acknowledged=bool(re.match(r'^Dạ anh[,!]?\s+',spoken,re.I))
        if acknowledged and len(spoken)<=180 and 0<time.monotonic()-self._last_acknowledged_at<25:
            spoken=re.sub(r'^Dạ anh[,!]?\s+','',spoken,flags=re.I)
            spoken=spoken[:1].upper()+spoken[1:]
        remaining[0]=spoken
        try:
            await asyncio.wait_for(super()._speak_segments(spoken,directory,generation,remaining),
                timeout=self.manager.data['maximum_response_seconds'])
            if acknowledged and self.player_status=='COMPLETED':self._last_acknowledged_at=time.monotonic()
        except asyncio.TimeoutError:
            # Cancellation terminates only this output's owned player and discards late generation.
            self.cancel();self.synthesis_status='CANCELLED';raise asyncio.CancelledError()

    def _play_managed(self,filename,generation,gain):
        if type(gain) not in (int,float) or not 0<=gain<=1:raise ValueError('Invalid per-player volume')
        env=os.environ.copy();env['SMART_TV_AUDIO_FILE']=str(Path(filename).resolve())
        env['SMART_TV_PLAYER_GAIN']=str(gain)
        env['SMART_TV_PLAYER_SECONDS']=str(self.manager.data['maximum_response_seconds'])
        self._play_process(['powershell.exe','-NoProfile','-NonInteractive','-STA','-ExecutionPolicy','Bypass',
            '-File',str(Path(__file__).with_name('smart_tv_voice_player.ps1'))],generation,env,
            timeout=self.manager.data['maximum_response_seconds']+10)

    def _play(self,filename,generation):
        if self.manager.data['gain']==1:return super()._play(filename,generation)
        return self._play_managed(filename,generation,self.manager.data['gain'])

    def _local_fallback(self,text,generation):
        # Preserve Vietnamese-only SAPI lookup; apply only this voice's volume, not master volume.
        if self.manager.data['gain']==1:
            try:
                result=super()._local_fallback(text,generation)
                if self.player_status=='COMPLETED':
                    self.last_fallback_provider='windows-sapi-vi';self.manager.record_health('sapi','AVAILABLE')
                return result
            except Exception:
                self.manager.record_health('sapi','ERROR');raise
        if self.manager.data['gain']==0:return
        # Existing local fallback has no verified per-voice gain hook. Avoid unexpectedly louder
        # speech when a quiet playback volume was explicitly requested.
        from smart_tv_audio import VietnameseVoiceUnavailable
        raise VietnameseVoiceUnavailable('Không có giọng Việt cục bộ đã xác minh hỗ trợ âm lượng này.')

    def set_speed(self,speed):
        actual='google' if self.last_synthesis and self.last_synthesis['provider'].startswith('Google') else None
        if speed!='normal' and (self.manager.health.get('edge')=='BLOCKED' or actual=='google'):
            return False
        self.cancel()
        return self.manager.set_speed(speed,actual)

    def health_snapshot(self):
        approval=self.manager.data['owner_approval']
        actual=self.last_synthesis.get('actual_profile') if self.last_synthesis else None
        return {'selected_profile':self.manager.profile.id,'selected_voice_id':self.manager.profile.voice_id,
            'configured_speed':self.manager.data['speed'],'gain':self.manager.data['gain'],
            'synthesis':self.synthesis_status,'player':self.player_status,
            'last_synthesis':self.last_synthesis,'provider_availability':dict(self.manager.health),
            'local_fallback_provider':self.last_fallback_provider,
            'speaker_output_verified':False,'voice_quality_approved':bool(approval and (actual is None or actual==approval['profile'])),
            'northern_female_voice':'NOT_VERIFIED'}


class VoicePreview:
    def __init__(self,manager,root):
        self.manager=manager;self.root=Path(root)

    def generate(self,profile_id=None,sample=1,speed='normal'):
        import copy
        from smart_tv_voice_profiles import defaults
        profile_id=profile_id or self.manager.profile.id
        profile=PROFILES.get(profile_id)
        if profile is None or not profile.capabilities.implemented:raise ValueError('Voice requires owner setup; not contacted')
        if profile.provider=='google' and not self.manager.google_authorized:raise ValueError('Google fallback not authorized')
        if speed not in SPEEDS or speed!='normal' and not profile.capabilities.synthesis_rate:raise ValueError('This provider does not support speed control')
        if type(sample) is not int or not 1<=sample<=len(PREVIEW_TEXTS):raise ValueError('Invalid sample')
        # RAM-only trial. Preview NEVER saves a selected profile or forges owner approval.
        trial=VoiceSelectionManager(self.root/'unused-preview-settings.json',self.manager.legacy_voice,self.manager.google_authorized)
        trial.data=copy.deepcopy(self.manager.data);trial.data.update(selected_profile=profile_id,speed=speed)
        output=NaturalSpeechOutput(trial)
        self.root.mkdir(parents=True,exist_ok=True)
        identity=secrets.token_hex(12);path=self.root/(identity+'.mp3')
        text=SpeechFormatter(trial.data['pronunciations']).format(PREVIEW_TEXTS[sample-1])
        try:
            asyncio.run(output._synthesize(text,str(path),0))
            meta=output.last_synthesis
            import hashlib
            receipt={'schema':1,'id':identity,'sample':sample,'requested_profile':profile_id,
                'actual_profile':meta['actual_profile'],'actual_voice_id':meta['voice_id'],
                'provider':meta['provider'],'speed':meta['actual_speed'],
                'audio_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
                'synthesis_status':'SYNTHESIS_SUCCESS','playback_process_status':'NOT_VERIFIED',
                'speaker_output_verified':False,'owner_quality_approved':False,
                'northern_female_voice':'NOT_VERIFIED','health':dict(trial.health)}
            atomic_write(self.root/(identity+'.json'),receipt)
            return receipt
        except BaseException:
            path.unlink(missing_ok=True);raise
        finally:output.close()

    def read(self,identity):
        import hashlib,re
        if not isinstance(identity,str) or not re.fullmatch(r'[a-f0-9]{24}',identity):raise ValueError('Invalid preview id')
        path=self.root/(identity+'.mp3');receipt_path=self.root/(identity+'.json')
        if path.is_symlink() or receipt_path.is_symlink() or path.resolve().parent!=self.root.resolve() or receipt_path.stat().st_size>16384:raise ValueError('Unsafe preview artifact')
        data=json.loads(receipt_path.read_text(encoding='utf-8'))
        if not isinstance(data,dict) or not isinstance(data.get('actual_profile'),str) or data['actual_profile'] not in PROFILES:
            raise ValueError('Invalid preview voice identity')
        if data.get('id')!=identity or path.stat().st_size>2*1024*1024 or not valid_mp3(path.read_bytes()) or hashlib.sha256(path.read_bytes()).hexdigest()!=data.get('audio_sha256'):
            raise ValueError('Preview audio/receipt integrity failed')
        return data,path

    def play(self,identity,*,muted=False):
        receipt,path=self.read(identity)
        output=NaturalSpeechOutput(self.manager)
        try:
            output._play_managed(path,0,0.0 if muted else min(self.manager.data['gain'],0.65))
            receipt['playback_process_status']='PLAYBACK_PROCESS_SUCCESS' if output.player_status=='COMPLETED' else 'ERROR'
            receipt['player_check_muted']=muted
            # Even a real player exit cannot verify physical audibility or voice quality.
            receipt['speaker_output_verified']=False
            atomic_write(self.root/(identity+'.json'),receipt)
            return receipt
        finally:output.close()

    def approve(self,identity,*,heard_and_approved=False):
        receipt,_=self.read(identity)
        self.manager.approve(receipt,heard_and_approved=heard_and_approved)
