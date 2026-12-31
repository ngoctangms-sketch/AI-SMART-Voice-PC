"""One utterance in flight; lesson time begins after owned playback completes."""
import json
from pathlib import Path
import threading
from smart_tv_kids import KidsSession, Reply
from smart_tv_kids_content import LEVELS

class KidsRuntime:
    def __init__(self,parent_gate,speech,say,*,clock=None,config_path=None):
        self.gate=parent_gate;self.speech=speech;self.say=say;self.lock=threading.RLock()
        limits=None;self.config_error=False
        if config_path is not None and Path(config_path).exists():
            try:
                config=json.loads(Path(config_path).read_text(encoding='utf-8'))
                if set(config)!={'schema','limits'} or config['schema']!=1:raise ValueError('Invalid kids configuration')
                limits=config['limits']
                # Validate before creating the actual state.
                KidsSession(limits=limits)
            except (OSError,ValueError,TypeError):self.config_error=True;limits=None
        self.session=KidsSession(**({'clock':clock} if clock else {}),limits=limits)
        if self.gate.locked():
            self.session.active=True;self.session.lesson_open=False
        self.audio=None

    @property
    def active(self):return self.session.active
    @property
    def followup_allowed(self):return self.session.followup_allowed

    def enter(self):
        with self.lock:
            # Fail closed in memory if persistent lock cannot be written.
            self.session.enter()
            try:self.gate.store_lock(True)
            except OSError:self.session.last_diagnostic='LOCK_IO_ERROR'

    def deliver(self,reply):
        if not reply.text:return
        before=self.speech.last_finished
        accepted=self.say(reply.text) is True
        if accepted:self.audio=(self.speech.generation,before,self.session.clock())
        else:
            self.audio=None;self.session.audio_complete(False)
            print('[Kids/AUDIO_ERROR]: Chưa nhận được giọng đọc; bài học tạm dừng, khóa trẻ em vẫn bật.')
        # Only deterministic curriculum/output is displayed, never input/transcripts.
        print('[Kids/'+reply.kind+']: '+reply.text)

    def command(self,text,*,wake=True):
        with self.lock:
            confidence=self.session.recognition_confidence;self.session.recognition_confidence=None
            self.audio=None
            reply=self.session.handle(text,confidence=confidence,wake=wake)
            self.deliver(reply)
            return True

    def pause(self,reason='PAUSED'):
        with self.lock:self.audio=None;self.session.pause(reason)

    def input_error(self,category):
        if not self.active:return
        self.pause('INPUT_ERROR')
        print('[Kids/INPUT_ERROR]: Chưa nghe được câu trả lời; kiểm tra microphone hoặc mạng. Không chấm đáp án. Gọi meo meo tiếp tục khi sẵn sàng.')

    def poll(self):
        with self.lock:
            if not self.active:return
            if self.audio is not None:
                generation,finished,started=self.audio
                if self.speech.generation!=generation:
                    self.audio=None;self.session.pause('CANCELLED');return
                if self.session.clock()-started>180:
                    self.speech.cancel();self.audio=None;self.session.audio_complete(False)
                    print('[Kids/AUDIO_TIMEOUT]: Dừng bài học; chưa xác nhận phát âm thanh.')
                    return
                if self.speech.busy:return
                if self.speech.last_finished<=finished:return
                success=self.speech.player_status=='COMPLETED'
                self.audio=None;self.session.audio_complete(success)
                if not success:
                    print('[Kids/AUDIO_ERROR]: Player chưa hoàn tất; không tiếp tục bài hoặc chấm đáp án.')
                    return
            reply=self.session.tick()
            if reply:self.deliver(reply)

    def parent_exit(self):
        with self.lock:
            if not self.gate.consume_unlock():return False
            # Disk latch must be cleared before adult privileges can be restored.
            try:self.gate.store_lock(False)
            except OSError:
                self.session.last_diagnostic='LOCK_IO_ERROR';return False
            self.audio=None
            self.session=KidsSession(clock=self.session.clock,limits=self.session.limits)
            return True

    def snapshot(self):
        # Progress is deliberately NOT persisted in runtime diagnostic files.
        return {'kids_mode':self.active,'lesson_open':self.session.lesson_open,
                'paused':self.session.paused,'status':self.session.last_diagnostic,
                'parent_pin_configured':self.gate.configured,'config_error':self.config_error,
                'progress_storage':'RAM_ONLY','transcripts_recorded':False,
                'northern_female_voice':'NOT_VERIFIED'}
