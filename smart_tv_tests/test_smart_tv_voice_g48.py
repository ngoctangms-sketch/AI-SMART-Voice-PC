"""G4.8 regression tests: synthetic speech, mocked providers/player; never use real audio."""
import asyncio
import copy
from decimal import Decimal
import hashlib
import json
import contextlib
import io
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock,patch
import aiohttp
import test_smart_tv_controller as fixtures
from smart_tv_audio import SpeechOutput,AudioPlaybackError
from smart_tv_voice_profiles import (PROFILES,VoiceSelectionManager,defaults,validate_settings,parse_voice_setting)
from smart_tv_natural_audio import NaturalSpeechOutput,VoicePreview
from smart_tv_speech_text import SpeechFormatter,integer_words,number_words,sentence_segments
from smart_tv_voice import capture_blocked,google_recognition,inspect_wake

MP3=b'\xff\xfb\x90\x00'+b'\0'*1024


class VietnameseFormattingTests(unittest.TestCase):
    def setUp(self):self.formatter=SpeechFormatter()

    def test_mathematics_expression_speech_has_natural_operators_and_numbers(self):
        self.assertEqual(self.formatter.format('50 * 4 = 200.'),'năm mươi nhân bốn bằng hai trăm.')
        self.assertEqual(self.formatter.format('10 / 2 + 3 = 8'),'mười chia hai cộng ba bằng tám')
        self.assertEqual(self.formatter.format('5 - 2 = 3'),'năm trừ hai bằng ba')
        self.assertEqual(self.formatter.format('-5 × 4'),'âm năm nhân bốn')

    def test_decimal_percentage_time_and_date_are_coherent(self):
        self.assertEqual(self.formatter.format('12,5%'),'mười hai phẩy năm phần trăm')
        self.assertEqual(self.formatter.format('14:05'),'mười bốn giờ năm phút')
        self.assertEqual(self.formatter.format('14:00'),'mười bốn giờ')
        self.assertEqual(self.formatter.format('ngày 21/10/2026'),'ngày hai mươi mốt tháng mười năm hai nghìn không trăm hai mươi sáu')
        self.assertEqual(self.formatter.format('31/02/2026'),'31/02/2026')
        self.assertEqual(self.formatter.format('25:99'),'25:99')

    def test_grouped_vnd_large_numbers_leading_zeros_and_versions(self):
        self.assertEqual(self.formatter.format('1.000.000 đồng.'),'một triệu đồng.')
        self.assertEqual(integer_words('1005'),'một nghìn không trăm linh năm')
        self.assertEqual(integer_words('1000000001'),'một tỷ không trăm linh một')
        self.assertEqual(integer_words('0012'),'không không một hai')
        self.assertEqual(number_words('1,25'),'một phẩy hai năm')
        self.assertEqual(self.formatter.format('v1.142.0'),'một chấm một bốn hai chấm không')
        self.assertEqual(len(integer_words('9'*25).split()),25)

    def test_invalid_and_unbounded_integer_does_not_execute_or_hang(self):
        for value in ('1+__import__(os)','9'*81,'1.5','NaN'):
            with self.assertRaises(ValueError):integer_words(value)

    def test_name_dictionary_only_changes_whole_names_in_spoken_copy(self):
        raw='Mở ChatGPT, Gemini, CIMCO, Siemens NX và Visual Studio Code.'
        spoken=self.formatter.format(raw)
        self.assertIn('chát gi pi ti',spoken);self.assertIn('xim cô',spoken)
        self.assertEqual(raw,'Mở ChatGPT, Gemini, CIMCO, Siemens NX và Visual Studio Code.')
        self.assertEqual(self.formatter.format('myChatGPTplugin'),'myChatGPTplugin')
        custom=SpeechFormatter({'ChatGPT':'chát gờ pê tê'})
        self.assertEqual(custom.format('ChatGPT'),'chát gờ pê tê')
        self.assertEqual(SpeechFormatter({'ChatGPT':'Gemini','Gemini':'tên khác'}).format('ChatGPT'),'Gemini')

    def test_unicode_and_urls_are_not_corrupted_or_used_as_commands(self):
        self.assertEqual(self.formatter.format('Gia\u0301 va\u0300ng'),'Giá vàng')
        url='https://example.org/50+4?x=200'
        self.assertEqual(self.formatter.format(url),url)
        self.assertEqual(self.formatter.format('user200@example.org'),'user200@example.org')
        self.assertIn('Dạ anh',self.formatter.format('Dạ anh, kết quả là 200.'))
        self.assertNotIn('Dạ',self.formatter.format('Kết quả là 40.'))

    def test_sentence_boundaries_preserve_words_and_never_add_waits(self):
        raw='Xin chào anh. Em đã sẵn sàng! Anh muốn mở gì?'
        self.assertEqual(sentence_segments(raw),['Xin chào anh.','Em đã sẵn sàng!','Anh muốn mở gì?'])
        long=('Giá vàng cập nhật hôm nay, mua vào một trăm triệu đồng, bán ra một trăm linh hai triệu đồng. '*20).strip()
        segments=sentence_segments(long)
        self.assertTrue(all(len(s)<=180 for s in segments))
        self.assertEqual(' '.join(segments).split(),long.split())
        with self.assertRaises(ValueError):sentence_segments(raw,400)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.path=self.root/'voices.json'
        self.manager=VoiceSelectionManager(self.path,google_authorized=True)

    def receipt(self,profile='google-vi'):
        return {'id':'a'*24,'actual_profile':profile,'actual_voice_id':PROFILES[profile].voice_id,
            'audio_sha256':hashlib.sha256(MP3).hexdigest(),'synthesis_status':'SYNTHESIS_SUCCESS','speed':'normal'}

    def test_default_keeps_original_voice_chain_without_inferred_approval(self):
        self.assertEqual(self.manager.profile.id,'legacy-edge');self.assertFalse(self.path.exists())
        self.assertIsNone(self.manager.data['owner_approval'])
        self.assertEqual(self.manager.data['gain'],1)

    def test_catalog_separates_documented_northern_gender_from_availability(self):
        rows={r['id']:r for r in self.manager.catalog()}
        self.assertEqual(rows['fpt-banmai']['accent'],'Northern')
        self.assertEqual(rows['fpt-banmai']['gender'],'Female')
        self.assertEqual(rows['fpt-banmai']['availability'],'REQUIRES_OWNER_SETUP')
        self.assertFalse(rows['fpt-banmai']['auditioned_and_approved'])
        self.assertEqual(rows['edge-hoaimy']['accent'],'NOT_VERIFIED')
        self.assertEqual(rows['google-vi']['gender'],'NOT_VERIFIED')

    def test_new_default_requires_actual_voice_identity_and_listening_approval(self):
        with self.assertRaises(ValueError):self.manager.approve(self.receipt())
        self.assertFalse(self.path.exists())
        wrong={**self.receipt(),'actual_voice_id':'made-up'}
        with self.assertRaises(ValueError):self.manager.approve(wrong,heard_and_approved=True)
        self.manager.approve(self.receipt(),heard_and_approved=True)
        self.assertEqual(self.manager.profile.id,'google-vi')
        self.assertTrue(self.manager.data['owner_approval']['heard_and_approved'])
        self.assertEqual(VoiceSelectionManager(self.path,google_authorized=True).profile.id,'google-vi')

    def test_invalid_config_is_preserved_and_falls_back_without_english_sapi(self):
        self.path.write_text('{broken',encoding='utf-8')
        manager=VoiceSelectionManager(self.path,google_authorized=True)
        self.assertTrue(manager.load_error);self.assertEqual(manager.profile.id,'legacy-edge')
        with self.assertRaises(ValueError):manager.save(defaults())
        self.assertEqual(self.path.read_text(encoding='utf-8'),'{broken')

    def test_invalid_settings_cannot_enable_paid_provider_or_false_approval(self):
        for values in ({'selected_profile':'fpt-banmai'},{'selected_profile':'google-vi'},{'gain':2},{'gain':True},
                       {'maximum_response_seconds':10000},{'speed':'warp'},{'pronunciations':{'ChatGPT':'<script>'}}):
            with self.subTest(values=values),self.assertRaises(ValueError):validate_settings({**defaults(),**values})

    def test_speed_is_capability_aware_and_does_not_fake_google_support(self):
        self.assertTrue(self.manager.set_speed('slow','edge'));self.assertEqual(self.manager.data['speed'],'slow')
        self.assertFalse(self.manager.set_speed('fast','google'));self.assertEqual(self.manager.data['speed'],'slow')
        self.assertTrue(self.manager.set_speed('normal','google'))

    def test_atomic_replace_failure_keeps_previous_data_and_removes_temp(self):
        self.manager.save(defaults());old=self.path.read_bytes()
        with patch('smart_tv_voice_profiles.os.replace',side_effect=OSError('disk unavailable')):
            with self.assertRaises(OSError):self.manager.set_speed('slow')
        self.assertEqual(self.path.read_bytes(),old);self.assertEqual(self.manager.data['speed'],'normal')
        self.assertFalse(list(self.root.glob('*.tmp')));self.assertTrue(list(self.root.glob('*.bak')))

    def test_rollback_is_atomic_and_keeps_approval_history_in_backup(self):
        self.manager.save(defaults());self.manager.approve(self.receipt(),heard_and_approved=True)
        self.manager.rollback();self.assertEqual(self.manager.profile.id,'legacy-edge')
        self.assertIsNone(self.manager.data['owner_approval']);self.assertGreaterEqual(len(list(self.root.glob('*.bak'))),2)

    def test_unconsented_google_remains_disabled_and_no_new_provider_is_called(self):
        manager=VoiceSelectionManager(self.path,google_authorized=False)
        self.assertEqual(next(v for v in manager.catalog() if v['id']=='google-vi')['availability'],'NOT_AUTHORIZED')
        with self.assertRaises(ValueError):manager.approve(self.receipt(),heard_and_approved=True)
        preview=VoicePreview(manager,self.root/'previews')
        with patch.object(NaturalSpeechOutput,'_synthesize') as synth:
            for voice in ('fpt-banmai','fpt-thuminh','google-vi'):
                with self.assertRaises(ValueError):preview.generate(voice)
            synth.assert_not_called()


class AudioIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.manager=VoiceSelectionManager(self.root/'voices.json',google_authorized=True)
        self.output=NaturalSpeechOutput(self.manager);self.addCleanup(self.output.close)

    def synth(self,output=None):
        output=output or self.output;path=self.root/'output.mp3'
        asyncio.run(output._synthesize('Xin chào anh.',str(path),output.generation));return path

    def test_missing_or_blocked_neural_provider_uses_authorized_google_but_not_claim_northern(self):
        error=aiohttp.WSServerHandshakeError(None,(),status=403,message='blocked')
        class Communicate:
            def __init__(self,*args,**kwargs):pass
            async def save(self,path):raise error
        with patch('smart_tv_audio.edge_tts.Communicate',Communicate),patch.object(self.output,'_google_audio',return_value=MP3):
            self.assertEqual(self.synth().read_bytes(),MP3)
            self.assertEqual(self.output.last_synthesis['actual_profile'],'google-vi')
            self.assertEqual(self.output.manager.health['edge'],'BLOCKED')
            self.assertEqual(self.output.last_synthesis['northern_female_voice'],'NOT_VERIFIED')
            self.assertEqual(self.output.player_status,'NOT_VERIFIED')

    def test_provider_speed_control_is_synthesis_rate_not_pitch_shift(self):
        self.manager.set_speed('slow')
        with patch('smart_tv_audio.edge_tts.Communicate') as create:
            self.output._edge_communicate('Dạ anh.')
        self.assertEqual(create.call_args.kwargs,{'rate':'-10%'})
        self.assertNotIn('pitch',create.call_args.kwargs)

    def test_selected_google_never_calls_edge_and_reports_actual_speed(self):
        receipt=SettingsTests.receipt(self)
        self.manager.approve(receipt,heard_and_approved=True)
        with patch.object(self.output,'_synthesize_edge') as edge,patch.object(self.output,'_google_audio',return_value=MP3):
            self.synth();edge.assert_not_called()
        self.assertEqual(self.output.last_synthesis['actual_speed'],'normal')

    def test_chosen_google_outage_falls_back_to_existing_edge_without_approving_its_quality(self):
        self.manager.approve(SettingsTests.receipt(self),heard_and_approved=True)
        async def edge(text,path,generation):Path(path).write_bytes(MP3)
        with patch.object(self.output,'_synthesize_google',side_effect=OSError('down')) as google,patch.object(self.output,'_synthesize_edge',side_effect=edge) as neural:
            self.synth();google.assert_called_once();neural.assert_called_once()
        self.assertEqual(self.output.last_synthesis['actual_profile'],'edge-hoaimy')
        self.assertEqual(self.manager.profile.id,'google-vi')
        self.assertEqual(self.manager.health['google'],'ERROR')
        self.assertFalse(self.output.health_snapshot()['voice_quality_approved'])

    def test_google_failure_is_bounded_and_worker_stays_usable(self):
        self.output.edge_unavailable_until=time.monotonic()+300
        with patch.object(self.output,'_google_audio',side_effect=OSError('network down')) as fetch:
            with self.assertRaises(OSError):self.synth()
        self.assertEqual(fetch.call_count,2);self.assertEqual(self.output.synthesis_status,'ERROR')
        with patch.object(self.output,'_google_audio',return_value=MP3):self.synth()
        self.assertEqual(self.output.synthesis_status,'PASS')

    def test_invalid_mp3_cannot_be_marked_as_synthesis_success(self):
        async def invalid(text,path,generation):Path(path).write_bytes(b'<html>not audio</html>')
        with patch.object(self.output,'_synthesize_google',side_effect=invalid),patch.object(self.output,'_synthesize_edge',side_effect=OSError()):
            with self.assertRaises(ValueError):self.synth()
        self.assertEqual(self.output.synthesis_status,'ERROR')

    def test_spoken_numbers_change_only_audio_copy_and_queue_retains_written_result(self):
        text='Dạ anh, kết quả là 200.'
        with patch.object(self.output,'start'):
            self.assertTrue(self.output.say(text));item=self.output.queue.get_nowait();self.output.queue.task_done()
        self.assertEqual(item[1],text)
        captured=[]
        async def segments(_self,spoken,*args):captured.append(spoken)
        with patch.object(SpeechOutput,'_speak_segments',segments):
            asyncio.run(self.output._speak_segments(text,str(self.root),0,[text]))
        self.assertEqual(captured,['Dạ anh, kết quả là hai trăm.'])

    def test_short_followup_does_not_repeat_acknowledgement_in_spoken_copy(self):
        captured=[];self.output._last_acknowledged_at=time.monotonic()-.1
        async def segments(_self,spoken,*args):captured.append(spoken)
        with patch.object(SpeechOutput,'_speak_segments',segments):
            asyncio.run(self.output._speak_segments('Dạ anh, kết quả là 40.',str(self.root),0,['raw']))
        self.assertEqual(captured,['Kết quả là bốn mươi.'])

    def test_exact_duplicate_reply_suppressed_but_new_generation_allowed(self):
        with patch.object(self.output,'start'):
            self.assertTrue(self.output.say('Dạ anh.'));self.assertFalse(self.output.say('Dạ anh.'))
            self.output.cancel();self.assertTrue(self.output.say('Dạ anh.'))

    def test_cancel_during_generation_does_not_play_or_fall_back(self):
        entered=threading.Event()
        async def delayed(*args):entered.set();await asyncio.sleep(30)
        with patch.object(self.output,'_synthesize',side_effect=delayed),patch.object(self.output,'_play') as play,patch.object(self.output,'_local_fallback') as fallback:
            self.output.say('Xin chào anh.');self.assertTrue(entered.wait(2));self.assertTrue(self.output.close())
        play.assert_not_called();fallback.assert_not_called();self.assertFalse(self.output.busy)
        self.assertFalse(self.output.microphone_blocked)

    def test_player_errors_clear_echo_active_state_without_faking_speaker_pass(self):
        process=Mock();process.wait.return_value=2;process.poll.return_value=2
        with patch('smart_tv_audio.subprocess.Popen',return_value=process):
            with self.assertRaises(AudioPlaybackError):self.output._play_process(['fixed-player'],0)
        self.assertFalse(self.output.playback_active.is_set());self.assertIsNone(self.output.process)
        self.assertFalse(self.output.health_snapshot()['speaker_output_verified'])

    def test_muted_player_gain_is_local_and_uses_fixed_file_arguments(self):
        with patch.object(self.output,'_play_process') as play:
            self.output._play_managed(self.root/'voice.mp3',0,0.0)
        args,generation,env=play.call_args.args
        self.assertEqual(env['SMART_TV_PLAYER_GAIN'],'0.0')
        self.assertIn('-STA',args);self.assertIn('-File',args)
        self.assertNotIn('shell',play.call_args.kwargs)
        self.assertNotIn('SetMasterVolume',str(args))

    def test_bounded_response_timeout_cancels_owned_generation(self):
        self.manager.data['maximum_response_seconds']=.05
        async def forever(*args):await asyncio.sleep(30)
        with patch.object(SpeechOutput,'_speak_segments',side_effect=forever):
            with self.assertRaises(asyncio.CancelledError):asyncio.run(self.output._speak_segments('Xin chào.',str(self.root),0,['Xin chào.']))
        self.assertEqual(self.output.synthesis_status,'CANCELLED');self.assertEqual(self.output.generation,1)

    def test_microphone_gate_blocks_playback_not_silent_generation(self):
        self.output.active.set();self.assertFalse(capture_blocked(self.output,time.monotonic()))
        self.output.playback_active.set();self.assertTrue(capture_blocked(self.output,time.monotonic()))


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.manager=VoiceSelectionManager(self.root/'voices.json',google_authorized=True)
        self.preview=VoicePreview(self.manager,self.root/'previews')

    def generate(self):
        with patch.object(NaturalSpeechOutput,'_google_audio',return_value=MP3),patch.object(NaturalSpeechOutput,'_synthesize_edge',side_effect=OSError('unavailable')):
            return self.preview.generate('edge-hoaimy')

    def test_preview_does_not_save_default_and_cannot_approve_failed_preferred_voice(self):
        receipt=self.generate()
        self.assertFalse(self.manager.path.exists());self.assertEqual(self.manager.profile.id,'legacy-edge')
        self.assertEqual(receipt['requested_profile'],'edge-hoaimy');self.assertEqual(receipt['actual_profile'],'google-vi')
        self.assertFalse(receipt['owner_quality_approved']);self.assertFalse(receipt['speaker_output_verified'])
        with self.assertRaises(ValueError):self.preview.approve(receipt['id'])
        self.preview.approve(receipt['id'],heard_and_approved=True)
        self.assertEqual(self.manager.profile.id,'google-vi')

    def test_preview_play_is_explicit_and_success_does_not_imply_audible_or_approved(self):
        with patch.object(NaturalSpeechOutput,'_play_managed') as player:
            receipt=self.generate();player.assert_not_called()
            def played(output,*args):output.player_status='COMPLETED'
            player.side_effect=None
            with patch.object(NaturalSpeechOutput,'_play_managed',played):receipt=self.preview.play(receipt['id'],muted=True)
        self.assertEqual(receipt['playback_process_status'],'PLAYBACK_PROCESS_SUCCESS')
        self.assertFalse(receipt['speaker_output_verified']);self.assertFalse(receipt['owner_quality_approved'])

    def test_tampered_audio_and_path_traversal_cannot_be_played_or_approved(self):
        receipt=self.generate();path=self.preview.root/(receipt['id']+'.mp3');path.write_bytes(b'changed')
        with self.assertRaises(ValueError):self.preview.approve(receipt['id'],heard_and_approved=True)
        for value in ('../voices','bad','a'*24+'/file'):
            with self.assertRaises(ValueError):self.preview.read(value)
        self.assertFalse(self.manager.path.exists())

    def test_failed_preview_cleans_incomplete_file(self):
        with patch.object(NaturalSpeechOutput,'_synthesize',side_effect=OSError('network unavailable')):
            with self.assertRaises(OSError):self.preview.generate('edge-hoaimy')
        self.assertFalse(list(self.preview.root.glob('*.mp3')));self.assertFalse(self.manager.path.exists())

    def test_actual_cli_help_and_catalog_work_without_audio_or_default_change(self):
        import preview_voice as cli
        with contextlib.redirect_stdout(io.StringIO()),self.assertRaises(SystemExit) as ended:
            cli.main(['--help'])
        self.assertEqual(ended.exception.code,0)
        output=io.StringIO()
        with contextlib.redirect_stdout(output),patch.object(cli,'VoiceSelectionManager',return_value=self.manager),patch.object(NaturalSpeechOutput,'_play_managed') as play:
            self.assertEqual(cli.main(['--voices']),0)
        self.assertEqual(json.loads(output.getvalue())['selected_profile'],'legacy-edge')
        play.assert_not_called();self.assertFalse(self.manager.path.exists())

    def test_actual_cli_cannot_enable_fpt_or_approve_before_listening_confirmation(self):
        import preview_voice as cli
        receipt=self.generate()
        with contextlib.redirect_stdout(io.StringIO()),patch.object(cli,'VoiceSelectionManager',return_value=self.manager),patch.object(cli,'VoicePreview',return_value=self.preview):
            self.assertEqual(cli.main(['--voice','fpt-banmai']),1)
            self.assertEqual(cli.main(['--approve',receipt['id']]),1)
            self.assertEqual(self.manager.profile.id,'legacy-edge')
            self.assertEqual(cli.main(['--approve',receipt['id'],'--heard-and-approve']),0)
            self.assertEqual(self.manager.profile.id,'google-vi')
            self.assertEqual(cli.main(['--rollback']),0)
        self.assertEqual(self.manager.profile.id,'legacy-edge')


class ProductionVoiceRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ControllerTests.setUpClass.__func__(cls)
        cls.real_invalidate=staticmethod(cls.app.invalidate_pending_answer)
    def setUp(self):fixtures.ControllerTests.setUp(self);self.app.CONVERSATION.clear()

    def test_new_production_output_is_natural_subclass_with_preserved_queue_and_echo(self):
        self.assertIsInstance(self.app.SPEECH_OUTPUT,NaturalSpeechOutput)
        self.assertEqual(self.app.SPEECH_OUTPUT.queue.maxsize,8)
        self.assertEqual(self.app.DIAGNOSTICS.snapshot()['version'],'G4.9.6')

    def test_fresh_wake_voice_settings_are_exclusive_and_no_wake_is_rejected(self):
        for raw,expected in (('meo meo nói chậm lại','slow'),('meo meo nói nhanh hơn','fast'),
                             ('meo meo nói bình thường','normal'),('meo meo thử giọng mới','preview'),('meo meo quay về giọng cũ','rollback')):
            recognition=google_recognition({'alternative':[{'transcript':raw,'confidence':.99}]})
            ticket=self.app.VOICE_GATE.begin_audio((raw+str(time.monotonic())).encode(),self.app.SPEECH_OUTPUT.capture_epoch)
            command,reason=self.app.recognized_command(recognition,ticket,0)
            self.assertFalse(reason)
            with patch.object(self.app,'handle_voice_setting') as handler:
                self.app.execute_smart_tv_command(command,wake_authorized=True);handler.assert_called_once_with(expected)
                handler.reset_mock();self.app.execute_smart_tv_command(command,wake_authorized=False);handler.assert_not_called()
        self.browser.assert_not_called();self.request_information.assert_not_called();self.control.assert_not_called()

    def test_calculator_200_40_100_still_runs_before_any_voice_or_web_fallback(self):
        for raw,value in (('50 nhân 4',200),('chia tiếp cho 5',40),('cộng thêm 60',100)):
            self.app.execute_smart_tv_command(raw,wake_authorized=value==200)
            self.assertEqual(self.app.CONVERSATION.last_result,Decimal(value))
        self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_voice_preview_command_does_not_select_a_new_profile_or_call_new_provider(self):
        original=copy.deepcopy(self.app.VOICE_SETTINGS.data)
        self.app.execute_smart_tv_command('thử giọng mới')
        self.assertIn('giọng hiện có',self.speak.call_args.args[0])
        self.assertEqual(self.app.VOICE_SETTINGS.data,original)

    def test_f8_keeps_cancelling_conversation_and_same_speech_output(self):
        self.app.CONVERSATION.activate()
        stop=Mock();stop.is_set.side_effect=[False,True]
        with patch.object(self.app.SPEECH_OUTPUT,'cancel') as cancel,patch.object(self.app,'invalidate_pending_answer',self.real_invalidate),\
             patch.object(self.app,'_runtime_stop',stop),patch.object(self.app.ctypes.windll.user32,'GetAsyncKeyState',return_value=0x8000) as key:
            self.app._interrupt_hotkey()
            cancel.assert_called_once()
            key.assert_called_once_with(0x77)
        self.assertFalse(self.app.CONVERSATION.active)


if __name__=='__main__':unittest.main()
