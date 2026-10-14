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

import edge_tts


class SpeechOutput:
    def __init__(self, voice='vi-VN-HoaiMyNeural'):
        self.voice = voice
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

    @property
    def busy(self):
        return self.active.is_set() or self.queue.unfinished_tasks > 0

    @property
    def microphone_blocked(self):
        # Generating a network TTS file is silent; allow a new command to cancel it.
        return self.playback_active.is_set() or time.monotonic() < self.echo_until

    def start(self):
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._worker, daemon=True, name='voice-output')
                self.thread.start()

    def say(self, text):
        if not text:
            return
        self.start()
        with self.lock:
            try:
                self.queue.put_nowait((self.generation, str(text)[:5000]))
                self.capture_epoch += 1
            except queue.Full:
                print('[Giọng nói]: Hàng đợi đầy; bỏ phản hồi mới để tránh đọc trễ.')

    def cancel(self):
        with self.lock:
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

    def _play_process(self, args, generation, env=None, timeout=300):
        with self.lock:
            if generation != self.generation:
                return
            self.playback_active.set()
            self.capture_epoch += 1
            try:
                self.process = subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL,
                                                stderr=subprocess.DEVNULL, creationflags=0x08000000)
            except Exception:
                self.echo_until = time.monotonic() + .35
                self.playback_active.clear()
                raise
            process = self.process
        try:
            code = process.wait(timeout=timeout)
            if code and generation == self.generation:
                raise RuntimeError('audio playback failed')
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
        self._play_process(['powershell', '-NoProfile', '-Command', script], generation, env)

    @staticmethod
    def _segments(text, maximum=120):
        # Giữ nguyên từ/số, ưu tiên ngắt câu; tránh yêu cầu TTS dài bị timeout.
        segments, words = [], []
        for word in re.findall(r'\S+', text):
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

    async def _synthesize(self, text, filename, generation):
        for attempt in range(2):
            if generation != self.generation:
                raise asyncio.CancelledError()
            try:
                await asyncio.wait_for(edge_tts.Communicate(text, self.voice).save(filename), timeout=20)
                if not Path(filename).is_file() or Path(filename).stat().st_size == 0:
                    raise edge_tts.exceptions.NoAudioReceived('Empty audio')
                return
            except (asyncio.TimeoutError, edge_tts.exceptions.NoAudioReceived, OSError) as exc:
                if attempt == 1:
                    raise
                print(f'[Giọng nói]: Tạo giọng lỗi {type(exc).__name__}; thử lại một lần.')
                await asyncio.sleep(.4)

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
        while True:
            generation, text = self.queue.get()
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
                    pass
                except Exception as exc:
                    with self.lock:
                        self.loop, self.task = None, None
                    if generation == self.generation:
                        print(f'[Giọng nói]: Không hoàn tất giọng mạng ({type(exc).__name__}); thử voice tiếng Việt cục bộ.')
                        self._local_fallback(remaining[0] or text, generation)
            except Exception as exc:
                print(f'[Giọng nói]: Không phát được ({type(exc).__name__}). Kiểm tra mạng, loa hoặc voice tiếng Việt Windows.')
            finally:
                with self.lock:
                    self.loop, self.task = None, None
                # Đợi âm dội tắt trước khi thu lại microphone.
                time.sleep(.35)
                self.last_finished = time.monotonic()
                self.active.clear()
                self.queue.task_done()
