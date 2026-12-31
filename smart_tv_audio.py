"""Đầu ra giọng nói tuần tự, hủy được; giữ edge_tts và VLC/Windows hiện có."""
import asyncio
import os
from pathlib import Path
import queue
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import aiohttp
import edge_tts

class AudioPlaybackError(RuntimeError):
    def __init__(self,code):
        super().__init__('Audio player failed with exit code '+str(code))
        self.exit_code=code


class VietnameseVoiceUnavailable(RuntimeError):
    pass


def valid_mp3(data):
    if len(data)<256:return False
    offset=0
    if data.startswith(b'ID3'):
        if len(data)<10 or any(c&0x80 for c in data[6:10]):return False
        offset=10+sum(c<<(7*(3-i)) for i,c in enumerate(data[6:10]))
    for i in range(offset,min(len(data)-3,offset+4096)):
        a,b,c=data[i:i+3]
        if a==255 and b&0xe0==0xe0 and (b>>3)&3!=1 and (b>>1)&3!=0 and (c>>4) not in (0,15) and (c>>2)&3!=3:
            return True
    return False


class SpeechOutput:
    def __init__(self, voice='vi-VN-HoaiMyNeural', google_fallback_enabled=False):
        self.voice = voice
        self.google_fallback_enabled=google_fallback_enabled is True
        self.edge_unavailable_until=0
        self.last_synthesis=None
        self.last_player_exit_code=None
        self.queue = queue.Queue(maxsize=8)
        self.active = threading.Event()
        self.lock = threading.RLock()
        self.generation = 0
        self.process = None
        self.loop, self.task = None, None
        self.thread = None
        self.last_finished = 0
        self.capture_epoch = 0
        self.playback_active = threading.Event()
        self.echo_until = 0
        self.synthesis_status='NOT_VERIFIED'
        self.player_status='NOT_VERIFIED'
        self.last_error_category='NONE'
        self._stop=threading.Event()
        self._closed=False

    @property
    def busy(self):
        return self.active.is_set() or self.queue.unfinished_tasks > 0

    @property
    def microphone_blocked(self):
        # Generating a network TTS file is silent; allow a new command to cancel it.
        return self.playback_active.is_set() or time.monotonic() < self.echo_until

    def start(self):
        with self.lock:
            if self._closed:return
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._worker, daemon=True, name='voice-output')
                self.thread.start()

    def say(self, text):
        if not text or self._closed:
            return False
        text = str(text)[:5000]
        if not text.strip():
            return False
        self.start()
        with self.lock:
            if self._closed:return False
            try:
                self.queue.put_nowait((self.generation, text))
                self.capture_epoch += 1
                return True
            except queue.Full:
                self.last_error_category='QUEUE_FULL'
                print('[Giọng nói]: Hàng đợi đầy; bỏ phản hồi mới để tránh đọc trễ.')
                return False

    def cancel(self):
        with self.lock:
            if self.busy:self.player_status='CANCELLED'
            self.generation += 1
            self.capture_epoch += 1
            while True:
                try:
                    self.queue.get_nowait()
                    self.queue.task_done()
                except queue.Empty:
                    break
            if self.process is not None and self.process.poll() is None:
                try:
                    self.process.terminate()
                except OSError:
                    pass
            if self.loop is not None and self.task is not None:
                try:
                    self.loop.call_soon_threadsafe(self.task.cancel)
                except RuntimeError:
                    pass

    def close(self,timeout=10):
        self._closed=True
        self._stop.set()
        self.cancel()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=timeout)
        return self.thread is None or not self.thread.is_alive()

    def _play_process(self, args, generation, env=None, timeout=300):
        with self.lock:
            if generation != self.generation:
                return
            self.playback_active.set()
            self.player_status='PLAYING'
            self.capture_epoch += 1
            try:
                self.process = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL,
                                                stderr=subprocess.DEVNULL, creationflags=0x08000000)
            except Exception:
                self.player_status='ERROR';self.last_error_category='TTS_PLAYBACK'
                self.echo_until = time.monotonic() + .35
                self.playback_active.clear()
                raise
            process = self.process
        try:
            code = process.wait(timeout=timeout)
            self.last_player_exit_code=code
            if code and generation == self.generation:
                self.player_status='ERROR';self.last_error_category='TTS_PLAYBACK'
                raise AudioPlaybackError(code)
            if generation == self.generation:
                self.player_status='COMPLETED'
                print(f'[Player]: {Path(args[0]).name}, exit={code}.')
            else:self.player_status='CANCELLED'
        except (OSError,subprocess.TimeoutExpired):
            self.player_status='ERROR';self.last_error_category='TTS_PLAYBACK'
            raise
        finally:
            try:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=3)
            finally:
                with self.lock:
                    self.process = None
                    self.echo_until = time.monotonic() + .35
                    self.playback_active.clear()

    def _play(self, filename, generation):
        for candidate in (r'C:\Program Files\VideoLAN\VLC\vlc.exe',
                          r'C:\Program Files (x86)\VideoLAN\VLC\vlc.exe'):
            if Path(candidate).is_file():
                try:
                    self._play_process([candidate, '-I', 'null', '--no-video', '--no-one-instance',
                                        '--play-and-exit', filename], generation)
                    return
                except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                    print(f'[Giọng nói]: VLC lỗi {type(exc).__name__}; thử phát cùng file bằng Windows.')
                    break
        # MediaPlayer chạy đến cuối file, thay giới hạn 12 giây của bản cũ.
        script = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore
$p = New-Object System.Windows.Media.MediaPlayer
try {
    $p.Open([System.Uri]::new($env:SMART_TV_AUDIO_FILE))
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while (-not $p.NaturalDuration.HasTimeSpan -and $timer.Elapsed.TotalSeconds -lt 8) {
        Start-Sleep -Milliseconds 50
    }
    if (-not $p.NaturalDuration.HasTimeSpan) { exit 2 }
    $duration = $p.NaturalDuration.TimeSpan.TotalSeconds
    $p.Play()
    $timer.Restart()
    while ($timer.Elapsed.TotalSeconds -lt ($duration + 0.3)) {
        Start-Sleep -Milliseconds 50
    }
} finally { $p.Close() }
'''
        env = os.environ.copy()
        env['SMART_TV_AUDIO_FILE'] = str(Path(filename).resolve())
        self._play_process(['powershell', '-NoProfile', '-STA', '-Command', script], generation, env)

    def _local_fallback(self, text, generation):
        # Chỉ chọn voice tiếng Việt đã có sẵn. Không tự tải voice hoặc đọc bằng voice sai ngôn ngữ.
        script = r'''
$ErrorActionPreference = 'Stop'
$voice = New-Object -ComObject SAPI.SpVoice
$vi = @($voice.GetVoices() | Where-Object { $_.GetAttribute('Language') -match '(^|;)42a(;|$)' })
if ($vi.Count -eq 0) { exit 3 }
$voice.Voice = $vi[0]
[void]$voice.Speak($env:SMART_TV_SPEECH_TEXT)
'''
        env = os.environ.copy()
        env['SMART_TV_SPEECH_TEXT'] = text
        try:
            self._play_process(['powershell', '-NoProfile', '-Command', script], generation, env)
        except AudioPlaybackError as exc:
            if exc.exit_code==3:
                raise VietnameseVoiceUnavailable('Windows không có giọng tiếng Việt; không đọc bằng giọng Anh.') from exc
            raise

    @staticmethod
    def _segments(text, maximum=120):
        # Giữ nguyên từ/số, ưu tiên ngắt câu; tránh yêu cầu TTS dài bị timeout.
        # Token quá dài được chia qua nhiều đoạn, không cắt bỏ ký tự.
        if type(maximum) is not int or maximum < 1:
            raise ValueError('maximum must be a positive integer')
        segments, words = [], []
        for word in re.findall(r'\S+', text):
            if len(word) > maximum:
                if words:
                    segments.append(' '.join(words))
                    words = []
                while len(word) > maximum:
                    segments.append(word[:maximum])
                    word = word[maximum:]
            if words and len(' '.join(words + [word])) > maximum:
                segments.append(' '.join(words))
                words = []
            words.append(word)
            if len(' '.join(words)) >= 60 and word.endswith(('.', '!', '?', ';', ':')):
                segments.append(' '.join(words))
                words = []
        if words:
            segments.append(' '.join(words))
        return segments

    def _edge_communicate(self, text):
        return edge_tts.Communicate(text, self.voice)

    async def _synthesize_edge(self, text, filename, generation):
        for attempt in range(2):
            if generation != self.generation:
                raise asyncio.CancelledError()
            try:
                await asyncio.wait_for(self._edge_communicate(text).save(filename), timeout=8)
                if not Path(filename).is_file() or not valid_mp3(Path(filename).read_bytes()):
                    raise edge_tts.exceptions.NoAudioReceived('Missing or invalid MP3')
                return
            except (asyncio.TimeoutError, edge_tts.exceptions.NoAudioReceived, OSError, aiohttp.ClientError) as exc:
                status=getattr(exc,'status',None)
                print(f'[TTS/Edge]: {type(exc).__name__}, HTTP={status if status else "không có"}.')
                if status in (400,401,403,404,429):
                    self.edge_unavailable_until=time.monotonic()+300
                    raise
                if attempt == 1:
                    raise
                print(f'[Giọng nói]: Tạo giọng lỗi {type(exc).__name__}; thử lại một lần.')
                await asyncio.sleep(.4)

    def _google_audio(self,text,generation):
        if generation!=self.generation:raise asyncio.CancelledError()
        if not text or len(text)>200:raise ValueError('Google TTS segment must be 1-200 characters')
        query=urllib.parse.urlencode({'ie':'UTF-8','client':'tw-ob','tl':'vi','q':text})
        request=urllib.request.Request('https://translate.google.com/translate_tts?'+query,
                                       headers={'User-Agent':'Mozilla/5.0','Accept':'audio/mpeg'})
        started=time.monotonic()
        with urllib.request.urlopen(request,timeout=5) as response:
            target=urllib.parse.urlsplit(response.geturl())
            if target.scheme!='https' or target.hostname!='translate.google.com':raise ValueError('Unexpected TTS redirect')
            if response.headers.get_content_type()!='audio/mpeg':raise ValueError('TTS response is not MP3')
            data=bytearray()
            while True:
                if generation!=self.generation:raise asyncio.CancelledError()
                if time.monotonic()-started>6:raise TimeoutError('Google TTS response timeout')
                chunk=response.read(65536)
                if not chunk:break
                data.extend(chunk)
                if len(data)>1024*1024:raise ValueError('TTS response too large')
        if not valid_mp3(data):raise ValueError('Invalid Google MP3')
        return bytes(data)

    async def _synthesize_google(self,text,filename,generation):
        for attempt in range(2):
            try:
                data=await asyncio.wait_for(asyncio.to_thread(self._google_audio,text,generation),timeout=7)
                if generation!=self.generation:raise asyncio.CancelledError()
                Path(filename).write_bytes(data)
                return
            except urllib.error.HTTPError as exc:
                if exc.code not in (500,502,503,504) or attempt==1:raise
            except (OSError,asyncio.TimeoutError):
                if attempt==1:raise
            await asyncio.sleep(.25)

    async def _synthesize(self,text,filename,generation):
        self.synthesis_status='GENERATING'
        provider='Edge TTS'
        try:
            if time.monotonic()<self.edge_unavailable_until:raise RuntimeError('Edge unavailable during bounded cooldown')
            await self._synthesize_edge(text,filename,generation)
        except asyncio.CancelledError:
            self.synthesis_status='CANCELLED'
            raise
        except (OSError,aiohttp.ClientError,asyncio.TimeoutError,edge_tts.exceptions.NoAudioReceived,RuntimeError):
            if not self.google_fallback_enabled:
                self.synthesis_status='ERROR';self.last_error_category='TTS_NETWORK'
                raise
            provider='Google Translate TTS (vi)'
            print('[TTS]: Dùng giọng Việt Google dự phòng đã được cho phép.')
            try:await self._synthesize_google(text,filename,generation)
            except asyncio.CancelledError:
                self.synthesis_status='CANCELLED'
                raise
            except Exception:
                self.synthesis_status='ERROR';self.last_error_category='TTS_NETWORK'
                raise
        self.last_synthesis={'provider':provider,'bytes':Path(filename).stat().st_size,'valid_mp3':True}
        self.synthesis_status='PASS'
        print(f'[TTS]: {provider}, MP3 hợp lệ, {self.last_synthesis["bytes"]} byte.')

    async def _speak_segments(self, text, directory, generation, remaining):
        with self.lock:
            if generation != self.generation:
                raise asyncio.CancelledError()
            self.loop, self.task = asyncio.get_running_loop(), asyncio.current_task()
        segments = self._segments(text)
        limiter = asyncio.Semaphore(2)

        async def generate(index, segment):
            async with limiter:
                filename = os.path.join(directory, f'{index}.mp3')
                await self._synthesize(segment, filename, generation)
                return filename

        # Hai yêu cầu song song; phát đoạn đầu ngay khi sẵn sàng, tạo đoạn tiếp trong lúc phát.
        tasks = [asyncio.create_task(generate(i, segment)) for i, segment in enumerate(segments)]
        try:
            for index, task in enumerate(tasks):
                remaining[0] = ' '.join(segments[index:])
                filename = await task
                if generation != self.generation:
                    raise asyncio.CancelledError()
                try:
                    await asyncio.to_thread(self._play, filename, generation)
                except Exception as exc:
                    print(f'[Giọng nói]: Phát âm thanh lỗi {type(exc).__name__}.')
                    raise
            remaining[0] = ''
            if generation == self.generation:
                print('[Giọng nói]: Đã phát xong phản hồi.')
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def _worker(self):
        while not self._stop.is_set():
            try:generation, text = self.queue.get(timeout=.15)
            except queue.Empty:continue
            remaining = [text]
            try:
                with self.lock:
                    if generation != self.generation:
                        continue
                    self.active.set()
                try:
                    with tempfile.TemporaryDirectory(prefix='meomeo_voice_') as directory:
                        asyncio.run(self._speak_segments(text, directory, generation, remaining))
                    with self.lock:
                        self.loop, self.task = None, None
                except asyncio.CancelledError:
                    self.synthesis_status='CANCELLED'
                except Exception as exc:
                    with self.lock:
                        self.loop, self.task = None, None
                    if generation == self.generation:
                        print(f'[Giọng nói]: Không hoàn tất giọng mạng ({type(exc).__name__}); thử voice tiếng Việt cục bộ.')
                        self._local_fallback(remaining[0] or text, generation)
            except Exception as exc:
                if isinstance(exc,VietnameseVoiceUnavailable):
                    self.last_error_category='TTS_VI_UNAVAILABLE'
                    print('[Giọng nói]: Windows không có giọng tiếng Việt dự phòng; không dùng giọng Anh.')
                else:
                    if self.last_error_category=='NONE':self.last_error_category='TTS_PLAYBACK'
                    print(f'[Giọng nói]: Không phát được ({type(exc).__name__}). Kiểm tra mạng, loa hoặc voice tiếng Việt Windows.')
            finally:
                with self.lock:
                    self.loop, self.task = None, None
                # Đợi âm dội tắt trước khi thu lại microphone.
                time.sleep(.35)
                self.last_finished = time.monotonic()
                self.active.clear()
                self.queue.task_done()
