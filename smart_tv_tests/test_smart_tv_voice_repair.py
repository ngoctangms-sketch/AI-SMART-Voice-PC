import asyncio
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock,patch
import urllib.error
import aiohttp
import edge_tts

from smart_tv_audio import AudioPlaybackError, SpeechOutput, VietnameseVoiceUnavailable, valid_mp3
import smart_tv_voice as voice
import test_smart_tv_controller as fixtures

MP3=b'\xff\xfb\x90\x00'+b'\0'*1024

class WakeRepairTests(unittest.TestCase):
    def test_requested_six_commands(self):
        for phrase,command in (
            ('meo meo mở YouTube','mở youtube'),('Meo meo, mở OLM','mở olm'),
            ('meo meo mở Netflix','mở netflix'),('mèo mèo mở YouTube','mở youtube'),
            ('mèo meo mở OLM','mở olm'),('meo mèo mở YouTube','mở youtube')):
            self.assertEqual(voice.extract_wake_command(phrase),command)

    def test_stt_accents_and_punctuation_only_affect_wake_matching(self):
        for phrase in ('méo mèo, mở OLM','mẹo mẹo mở OLM','mẽo mêo mở OLM',
                       'meo, meo: mở OLM','này, meo meo mở OLM'):
            self.assertEqual(voice.extract_wake_command(phrase),'mở olm',phrase)

    def test_negative_open_request_cannot_launch_an_application(self):
        for phrase in ('meo meo đừng mở YouTube','meo meo không mở Netflix','meo meo chưa phát video'):
            self.assertIsNone(voice.extract_wake_command(phrase),phrase)

    def test_existing_cancel_shutdown_command_is_preserved(self):
        self.assertEqual(voice.extract_wake_command('meo meo đừng tắt máy'),'đừng tắt máy')

    def test_invalid_or_embedded_wake_does_not_activate(self):
        for phrase in ('meo','mèo','meo mở OLM','eo eo mở YouTube','họ nói meo meo mở YouTube',
                       'đừng meo meo mở OLM','meomeow mở OLM','mèo và mèo mở OLM'):
            self.assertIsNone(voice.extract_wake_command(phrase))


class AudioRepairBaselineTests(unittest.TestCase):
    def test_handshake_503_is_retried_once(self):
        attempts=[]
        class Communicate:
            def __init__(self,*args,**kwargs):pass
            async def save(self,filename):
                attempts.append(filename)
                if len(attempts)==1:raise aiohttp.WSServerHandshakeError(None,(),status=503,message='service unavailable')
                Path(filename).write_bytes(MP3)
        with tempfile.TemporaryDirectory() as directory,patch('smart_tv_audio.edge_tts.Communicate',Communicate):
            asyncio.run(SpeechOutput()._synthesize('Xin chào',str(Path(directory)/'voice.mp3'),0))
        self.assertEqual(len(attempts),2)

    def test_html_or_non_audio_response_is_not_accepted_as_a_voice_file(self):
        class Communicate:
            def __init__(self,*args,**kwargs):pass
            async def save(self,filename):Path(filename).write_bytes(b'<html>blocked</html>')
        with tempfile.TemporaryDirectory() as directory,patch('smart_tv_audio.edge_tts.Communicate',Communicate):
            with self.assertRaises(edge_tts.exceptions.NoAudioReceived):
                asyncio.run(SpeechOutput()._synthesize('Xin chào',str(Path(directory)/'voice.mp3'),0))


class FallbackRepairTests(unittest.TestCase):
    def test_google_fallback_requires_explicit_enablement(self):
        output=SpeechOutput()
        error=aiohttp.WSServerHandshakeError(None,(),status=403,message='forbidden')
        async def fail(*args):raise error
        with tempfile.TemporaryDirectory() as directory,patch.object(output,'_synthesize_edge',side_effect=fail),patch.object(output,'_google_audio') as google:
            with self.assertRaises(aiohttp.WSServerHandshakeError):
                asyncio.run(output._synthesize('Xin chào',str(Path(directory)/'out.mp3'),0))
        google.assert_not_called()

    def test_edge_403_falls_back_once_and_cooldown_avoids_repeated_handshakes(self):
        output=SpeechOutput(google_fallback_enabled=True)
        calls=[]
        class Communicate:
            def __init__(self,*args):pass
            async def save(self,filename):
                calls.append(filename)
                raise aiohttp.WSServerHandshakeError(None,(),status=403,message='forbidden')
        with tempfile.TemporaryDirectory() as directory,patch('smart_tv_audio.edge_tts.Communicate',Communicate),patch.object(output,'_google_audio',return_value=MP3) as google:
            for index in range(2):asyncio.run(output._synthesize('Xin chào',str(Path(directory)/f'{index}.mp3'),0))
        self.assertEqual(len(calls),1);self.assertEqual(google.call_count,2)
        self.assertTrue(output.last_synthesis['valid_mp3']);self.assertIn('Google',output.last_synthesis['provider'])

    def test_google_403_and_429_are_not_retried_or_bypassed(self):
        for code in (403,429):
            output=SpeechOutput(google_fallback_enabled=True)
            error=urllib.error.HTTPError('https://translate.google.com/',code,'blocked',None,None)
            with tempfile.TemporaryDirectory() as directory,patch.object(output,'_google_audio',side_effect=error) as fetch:
                with self.assertRaises(urllib.error.HTTPError):
                    asyncio.run(output._synthesize_google('Xin chào',str(Path(directory)/'out.mp3'),0))
            fetch.assert_called_once()

    def test_google_503_has_one_retry(self):
        output=SpeechOutput(google_fallback_enabled=True)
        error=urllib.error.HTTPError('https://translate.google.com/',503,'temporary',None,None)
        with tempfile.TemporaryDirectory() as directory,patch.object(output,'_google_audio',side_effect=[error,MP3]) as fetch:
            file=Path(directory)/'out.mp3'
            asyncio.run(output._synthesize_google('Xin chào',str(file),0))
            self.assertEqual(file.read_bytes(),MP3)
        self.assertEqual(fetch.call_count,2)

    def test_cancelled_google_result_cannot_write_or_play_late_audio(self):
        import threading
        entered,release=threading.Event(),threading.Event()
        output=SpeechOutput(google_fallback_enabled=True)
        def fetch(*args):entered.set();release.wait(2);return MP3
        async def run(file):
            task=asyncio.create_task(output._synthesize_google('Xin chào',str(file),0))
            for _ in range(100):
                if entered.is_set():break
                await asyncio.sleep(.01)
            self.assertTrue(entered.is_set())
            output.cancel();release.set()
            with self.assertRaises(asyncio.CancelledError):await task
        with tempfile.TemporaryDirectory() as directory,patch.object(output,'_google_audio',side_effect=fetch),patch.object(output,'_play') as play:
            file=Path(directory)/'out.mp3'
            asyncio.run(run(file));self.assertFalse(file.exists())
        play.assert_not_called()

    def test_cancelled_edge_request_does_not_fall_back(self):
        output=SpeechOutput(google_fallback_enabled=True);output.cancel()
        with tempfile.TemporaryDirectory() as directory,patch.object(output,'_google_audio') as google:
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(output._synthesize('Xin chào',str(Path(directory)/'out.mp3'),0))
        google.assert_not_called()

    def test_mp3_validation_rejects_empty_html_and_invalid_headers(self):
        for data in (b'',b'<html>403</html>'*100,b'ID3'+b'\0'*1000,b'\xff\xff\xff\xff'+b'\0'*1000):
            self.assertFalse(valid_mp3(data))
        self.assertTrue(valid_mp3(MP3))

    def test_google_uses_encoded_text_https_vi_and_bounded_response(self):
        output=SpeechOutput(google_fallback_enabled=True)
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        response.geturl.return_value='https://translate.google.com/translate_tts'
        response.headers.get_content_type.return_value='audio/mpeg'
        response.read.side_effect=[MP3,b'']
        text='giá vàng & thời tiết'
        with patch('smart_tv_audio.urllib.request.urlopen',return_value=response) as request:
            self.assertEqual(output._google_audio(text,0),MP3)
        from urllib.parse import urlsplit,parse_qs
        args,kwargs=request.call_args
        query=parse_qs(urlsplit(args[0].full_url).query)
        self.assertEqual(query['tl'],['vi']);self.assertEqual(query['q'],[text])
        self.assertEqual(kwargs['timeout'],5)

    def test_google_does_not_accept_wrong_host_mime_or_large_body(self):
        for host,mime,data in [('https://example.org/voice','audio/mpeg',MP3),
                               ('https://translate.google.com/translate_tts','text/html',MP3),
                               ('https://translate.google.com/translate_tts','audio/mpeg',b'x'*(1024*1024+1))]:
            output=SpeechOutput(google_fallback_enabled=True)
            response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
            response.geturl.return_value=host;response.headers.get_content_type.return_value=mime
            response.read.side_effect=[data,b'']
            with patch('smart_tv_audio.urllib.request.urlopen',return_value=response):
                with self.assertRaises(ValueError):output._google_audio('Xin chào',0)

    def test_missing_windows_vi_voice_is_not_reported_as_player_or_network_error(self):
        output=SpeechOutput()
        with patch.object(output,'_play_process',side_effect=AudioPlaybackError(3)):
            with self.assertRaises(VietnameseVoiceUnavailable):output._local_fallback('Xin chào',0)

    def test_player_nonzero_status_is_recorded_and_raises(self):
        output=SpeechOutput()
        process=Mock();process.wait.return_value=2;process.poll.return_value=2
        with patch('smart_tv_audio.subprocess.Popen',return_value=process):
            with self.assertRaises(AudioPlaybackError):output._play_process(['mock-player'],0)
        self.assertEqual(output.last_player_exit_code,2)
        self.assertFalse(output.playback_active.is_set())


class VoiceRepairRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)
    setUp=fixtures.ControllerTests.setUp

    def test_bare_wake_calls_vietnamese_speak_with_the_official_unaccented_name(self):
        self.app.execute_smart_tv_command(self.app.extract_command('meo meo'))
        self.speak.assert_called_once_with('meo meo đang nghe anh.')

    def test_youtube_olm_netflix_vtv_and_windows_still_use_the_old_routes(self):
        for phrase in ('meo meo mở YouTube','Meo meo, mở OLM','meo meo mở Netflix','meo meo mở VTV Go'):
            self.app.execute_smart_tv_command(self.app.extract_command(phrase))
        self.assertEqual(self.browser.call_count,4)
        self.request_information.assert_not_called();self.speak.assert_not_called()

    def test_negative_request_cannot_enter_followup_information_or_app_routing(self):
        app=self.app
        ticket=app.VOICE_GATE.begin_audio(b'negative-'+str(time.time_ns()).encode(),app.SPEECH_OUTPUT.capture_epoch)
        command,reason=app.recognized_command(voice.Recognition('meo meo đừng mở YouTube'),ticket,time.monotonic()+10)
        self.assertIsNone(command);self.assertIn('phủ định',reason)
        self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_transcript_logging_redacts_private_data_and_unknown_speech(self):
        for value in ('meo meo mật khẩu là private123','meo meo tìm Google token secret-value','user@example.com','123456789'):
            logged=voice.diagnostic_text(value)
            self.assertNotIn('private123',logged);self.assertNotIn('secret-value',logged)
            self.assertNotIn('user@example.com',logged);self.assertNotIn('123456789',logged)
        self.assertEqual(voice.diagnostic_text('Meo meo, mở OLM'),'meo meo, mở olm')

    def test_no_or_invalid_transcript_cannot_activate_wake(self):
        for result in ({},None,{'alternative':[{'transcript':''}]},{'alternative':[{'transcript':'\x00meo meo mở OLM'}]}):
            with self.assertRaises(ValueError):voice.google_recognition(result)

    def test_official_name_is_unique_but_stt_accent_variants_are_internal(self):
        self.assertEqual(voice.WAKE_WORD_NAME,'meo meo')
        self.assertEqual(self.app.WAKE_WORDS,['meo meo'])
        self.assertEqual(voice.extract_wake_command('mèo mèo mở YouTube'),'mở youtube')
