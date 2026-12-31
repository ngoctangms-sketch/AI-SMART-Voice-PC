"""Offline child curriculum and real dispatcher boundary tests, no real child audio."""
import contextlib
import ast
import copy
import ctypes
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock,patch
from smart_tv_kids import KidsSession,entry_intent,Reply
from smart_tv_kids_content import (table_entries,number,answer_number,make_question,
    LEVELS,TOPICS,STORIES,conversation,text_answer,LETTER_QUESTION)
from smart_tv_kids_runtime import KidsRuntime
from smart_tv_parent import ParentGate,ParentConsole,setup_console,atomic_json
from smart_tv_voice import VoiceGate,google_recognition,inspect_wake
import test_smart_tv_controller as fixtures

class CurriculumTests(unittest.TestCase):
    def test_multiplication_every_entry_in_all_ten_tables(self):
        for n in range(1,11):
            entries=table_entries(n)
            self.assertEqual(len(entries),10)
            for i,text in enumerate(entries,1):
                self.assertEqual(text,f'{number(n)} nhân {number(i)} bằng {number(n*i)}.')

    def test_division_every_entry_exact_in_all_ten_tables(self):
        for n in range(1,11):
            for i,text in enumerate(table_entries(n,True),1):
                self.assertEqual((n*i)//n,i);self.assertEqual((n*i)%n,0)
                self.assertEqual(text,f'{number(n*i)} chia {number(n)} bằng {number(i)}.')

    def test_table_boundaries_reject_bool_zero_negative_and_over_ten(self):
        for n in (True,False,0,-1,11,100,'2',2.5):
            with self.assertRaises(ValueError):table_entries(n)

    def test_vietnamese_numbers_zero_to_one_hundred_round_trip(self):
        for n in range(101):self.assertEqual(answer_number(number(n)),n)

    def test_spoken_answer_wrappers_and_variants(self):
        for text,n in (('Bằng bảy',7),('Đáp án là hai mươi tư',24),('Con nghĩ là mười lăm',15),('một trăm',100),('21',21),('hai mươi mốt',21),('mười bốn ạ',14)):
            self.assertEqual(answer_number(text),n,text)

    def test_full_string_answers_do_not_extract_digits_from_private_or_command_text(self):
        for text in ('mở youtube 5','số điện thoại 0900000000','12 hoặc 15','-1','101','1.5','__import__ os','năm rồi sáu'):
            self.assertIsNone(answer_number(text),text)

    def test_all_topics_bounded_and_deterministic_at_each_level(self):
        for level,limit in LEVELS.items():
            for topic in TOPICS:
                for i in range(30):
                    q=make_question(topic,i,limit)
                    self.assertEqual(q,make_question(topic,i,limit));self.assertIs(type(q.answer),int)
                    self.assertTrue(0<=q.answer<=limit,(level,topic,q))

    def test_custom_minimum_range_is_respected_by_every_topic(self):
        for topic in TOPICS:
            for i in range(20):self.assertTrue(0<=make_question(topic,i,5).answer<=5)

    def test_add_subtract_missing_word_compare_count_answers(self):
        for i in range(25):
            add=make_question('add',i);sub=make_question('subtract',i)
            missing=make_question('missing',i);word=make_question('word',i)
            self.assertEqual(add.answer,word.answer)
            self.assertEqual(sub.answer+missing.answer,add.answer)
            self.assertGreater(make_question('compare',i).answer,sub.answer)
            self.assertEqual(make_question('count',i).answer,make_question('recognition',i).answer+1)

    def test_question_generators_reject_invalid_topics_and_bounds(self):
        for topic,limit in (('adult',20),('add',101),('add',True),('add',0)):
            with self.assertRaises(ValueError):make_question(topic,0,limit)

    def test_original_stories_short_labeled_fiction_and_no_web(self):
        self.assertEqual(len(STORIES),3);self.assertIn('tưởng tượng',STORIES[0])
        self.assertLess(sum(len(s) for s in STORIES),900)
        for text in STORIES:self.assertNotIn('http',text)

class SessionTests(unittest.TestCase):
    def setUp(self):
        self.now=100.;self.s=KidsSession(clock=lambda:self.now);self.s.enter()
    def say(self,text,confidence=.99,wake=True):
        result=self.s.handle(text,confidence=confidence,wake=wake)
        if result.text:self.s.audio_complete(True)
        return result
    def ask(self):return self.say('cô dạy con học toán')

    def test_every_requested_entry_phrase_is_identified(self):
        for text in ('bật chế độ học sinh lớp một','cô giáo dạy con học toán','cô dạy con học toán','con muốn học bảng nhân','cô kể chuyện cho con nghe','đố con một câu toán','kết thúc giờ học','đọc bảng chia hai'):
            self.assertTrue(entry_intent(text),text)
        for text in ('mở youtube','đọc tin hôm nay','tính 50 nhân 4','mở OLM'):self.assertFalse(entry_intent(text))

    def test_acceptance_first_question_and_spoken_correct_answer(self):
        r=self.ask();self.assertEqual(r.kind,'question');self.assertEqual(self.s.pending.question.answer,4)
        r=self.say('bằng bốn',wake=False)
        self.assertEqual(r.kind,'correct');self.assertEqual(self.s.correct,1);self.assertIsNone(self.s.pending)
        self.assertEqual(r.text.count('?'),1)

    def test_one_pending_question_until_child_wants_next(self):
        self.ask();self.say('bốn');self.assertIsNone(self.s.pending)
        self.assertEqual(self.s.await_choice,'next');self.say('có',wake=False)
        self.assertIsNotNone(self.s.pending);self.assertEqual(self.s.answered,1)

    def test_wrong_answer_first_hint_does_not_reveal_solution(self):
        self.ask();q=self.s.pending.question
        r=self.say('chín');self.assertEqual(r.kind,'hint');self.assertNotIn(q.solution,r.text)
        self.assertEqual(self.s.answered,0);self.assertEqual(self.s.pending.attempts,1)

    def test_third_wrong_answer_reveals_and_records_one_attempted_question(self):
        self.ask();self.say('chín');self.say('chín');r=self.say('chín')
        self.assertEqual(r.kind,'solution');self.assertEqual(self.s.answered,1);self.assertEqual(self.s.correct,0)

    def test_explicit_help_can_reveal_without_shame(self):
        self.ask();r=self.say('con không biết')
        self.assertEqual(r.kind,'solution');self.assertNotIn('kém',r.text);self.assertEqual(self.s.answered,1)

    def test_hint_skip_repeat_and_summary(self):
        self.ask();prompt=self.s.pending.question.prompt
        self.assertEqual(self.say('đọc lại').text,prompt)
        self.say('tiếp tục');self.assertEqual(self.say('gợi ý').kind,'hint')
        self.assertEqual(self.say('bỏ qua').kind,'choice');self.assertEqual(self.s.answered,0)
        self.assertIn('không',self.say('tổng kết').text)

    def test_uncertain_answer_requires_polite_confirmation(self):
        self.ask();r=self.say('bốn',confidence=.6)
        self.assertEqual(r.kind,'confirm_answer');self.assertEqual(self.s.correct,0)
        self.assertEqual(self.say('đúng rồi',confidence=None,wake=False).kind,'correct')

    def test_missing_confidence_does_not_invent_accuracy(self):
        self.ask();self.assertEqual(self.say('bốn',confidence=None).kind,'confirm_answer')
        self.assertEqual(self.s.correct,0)

    def test_child_rejecting_recognized_answer_clears_proposal(self):
        self.ask();self.say('bốn',confidence=None)
        self.assertIsNotNone(self.s.pending.proposed)
        self.assertEqual(self.say('không phải').kind,'uncertain')
        self.assertIsNone(self.s.pending.proposed);self.assertEqual(self.s.correct,0)

    def test_unclear_transcript_does_not_change_pending_score(self):
        self.ask();r=self.say('năm hoặc bốn',confidence=.99)
        self.assertEqual(r.kind,'uncertain');self.assertEqual(self.s.pending.attempts,0)

    def test_unknown_text_answer_not_echoed_in_tts(self):
        self.say('dạy con chữ a');r=self.say('Tên con là Nguyễn Văn Bí Mật')
        self.assertNotIn('Nguyễn',r.text);self.assertEqual(self.s.correct,0)

    def test_table_single_fact_per_utterance_and_chunk_after_three(self):
        self.assertEqual(self.say('đọc bảng nhân hai').text,table_entries(2)[0])
        self.now+=2;self.assertEqual(self.s.tick().text,table_entries(2)[1]);self.s.audio_complete(True)
        self.now+=2;self.assertEqual(self.s.tick().text,table_entries(2)[2]);self.s.audio_complete(True)
        self.now+=2;self.assertEqual(self.s.tick().kind,'choice');self.s.audio_complete(True)
        self.assertEqual(self.s.await_choice,'table_chunk')
        self.assertEqual(self.say('tiếp tục').text,table_entries(2)[3])

    def test_all_ten_tables_routed_by_spoken_number(self):
        for division in (False,True):
            for n in range(1,11):
                self.assertEqual(self.say('đọc bảng '+('chia ' if division else 'nhân ')+number(n)).text,table_entries(n,division)[0])

    def test_whole_tables_request_asks_selection_and_does_not_dump(self):
        r=self.say('đọc bảng cửu chương');self.assertEqual(r.kind,'choose_table');self.assertFalse(self.s.sequence)
        self.assertEqual(self.say('năm',wake=False).text,table_entries(5)[0])

    def test_division_choice_and_optional_grade_one_explanation(self):
        r=self.say('đọc bảng chia');self.assertIn('làm quen thêm',r.text)
        self.assertEqual(self.say('ba',wake=False).text,table_entries(3,True)[0])

    def test_yes_at_chunk_means_continue_and_quiz_is_explicit(self):
        self.say('đọc bảng nhân hai')
        for _ in range(3):
            self.now+=2;r=self.s.tick();self.s.audio_complete(True)
        self.assertEqual(self.s.await_choice,'table_chunk')
        self.assertEqual(self.say('có').text,table_entries(2)[3])
        for _ in range(3):
            self.now+=2;r=self.s.tick();self.s.audio_complete(True)
        self.assertEqual(self.say('làm câu đố').kind,'question')

    def test_direct_exact_division_and_reject_remainders_zero(self):
        self.assertIn('mười hai chia ba bằng bốn',self.say('12 chia 3 bằng mấy').text)
        for text in ('7 chia 2','8 chia 0'):self.assertEqual(self.say(text).kind,'bounds')

    def test_beginner_and_standard_limits_optional_advanced(self):
        self.say('mới bắt đầu');self.assertEqual(self.s.level,'beginner')
        self.assertEqual(self.say('12 cộng 1').kind,'bounds')
        self.say('lớp một');self.assertEqual(self.s.level,'grade1')
        self.assertEqual(self.say('12 cộng 1').kind,'explain')
        r=self.say('nâng cao');self.assertIn('không bắt buộc',r.text)
        self.assertEqual(self.say('10 nhân 10').kind,'explain')
        self.assertEqual(self.say('100 nhân 100').kind,'bounds')

    def test_level_selection_yes_starts_question_and_mode_entry_menu_is_usable(self):
        self.assertEqual(self.say('bật chế độ học sinh lớp một').kind,'choice_level')
        self.assertEqual(self.say('có',wake=False).kind,'question')
        self.assertEqual(self.say('bật chế độ trẻ em').kind,'menu')
        self.assertEqual(self.say('học toán',wake=False).kind,'question')

    def test_ranges_reject_excessive_or_malformed_values(self):
        for value in ({'beginner':1000,'grade1':20,'advanced':100},{'beginner':10},{'beginner':True,'grade1':20,'advanced':100}):
            with self.assertRaises(ValueError):KidsSession(limits=value)

    def test_end_lesson_never_unlocks_and_no_wake_after_end(self):
        self.ask();r=self.say('kết thúc giờ học')
        self.assertEqual(r.kind,'end');self.assertTrue(self.s.active);self.assertFalse(self.s.lesson_open)
        self.assertEqual(self.say('mở youtube',wake=False).kind,'no_session')

    def test_voice_exit_and_wake_alone_never_unlock(self):
        for text in ('','thoát chế độ trẻ em','tắt chế độ học sinh','về chế độ người lớn','mã pin là 123456'):
            self.say(text);self.assertTrue(self.s.active)

    def test_pause_resume_repeat_stop_and_slower_pacing(self):
        first=self.say('đọc bảng nhân ba').text
        self.assertEqual(self.say('dừng đọc').kind,'stop');self.now+=15;self.assertIsNone(self.s.tick())
        self.assertEqual(self.say('đọc lại').text,first)
        self.say('đọc chậm lại');self.assertTrue(self.s.slower)
        self.assertEqual(self.say('tiếp tục').text,table_entries(3)[1])
        self.assertAlmostEqual(self.s.ready_at,self.now+2.5)

    def test_silence_one_reminder_then_pause_without_unlock(self):
        self.ask();self.now+=76;r=self.s.tick();self.assertEqual(r.kind,'silence');self.s.audio_complete(True)
        self.now+=76;self.assertIsNone(self.s.tick());self.assertTrue(self.s.active);self.assertFalse(self.s.lesson_open)

    def test_session_timeout_retains_privilege_latch(self):
        self.ask();self.now+=901;self.assertEqual(self.s.tick().kind,'end');self.assertTrue(self.s.active)

    def test_no_wake_followups_only_after_audio_and_in_lesson(self):
        self.s.handle('đố con toán đi');self.assertFalse(self.s.followup_allowed)
        self.s.audio_complete(True);self.assertTrue(self.s.followup_allowed)
        self.now+=76;self.assertFalse(self.s.followup_allowed)

    def test_audio_error_and_input_pause_do_not_grade_pending_answer(self):
        self.s.handle('đố con toán đi');self.s.audio_complete(False)
        self.assertTrue(self.s.active);self.assertTrue(self.s.paused)
        self.assertEqual(self.say('bốn').kind,'paused');self.assertEqual(self.s.correct,0)

    def test_letter_and_syllable_feedback_is_not_pronunciation_scoring(self):
        self.say('dạy con chữ a');r=self.say('chữ a')
        self.assertEqual(r.kind,'correct');self.assertIn('chưa chấm cách phát âm',r.text)
        self.say('dạy con ghép vần');r=self.say('ba')
        self.assertEqual(r.kind,'correct');self.assertIn('chưa chấm cách phát âm',r.text)

    def test_language_comprehension_and_animal_vocabulary(self):
        self.say('đọc một câu ngắn');self.assertEqual(self.say('bé tưới cây').kind,'correct')
        self.say('đố con tên con vật');self.assertEqual(self.say('con mèo').kind,'correct')

    def test_polite_vietnamese_vocabulary_answer(self):
        self.say('đố con tên con vật');self.assertEqual(self.say('con mèo ạ').kind,'correct')

    def test_letter_a_must_not_be_removed_as_polite_particle(self):
        for answer in ('a','chữ a','chữ a ạ'):
            self.say('dạy con chữ a');self.assertEqual(self.say(answer).kind,'correct',answer)

    def test_more_letters_and_common_word_have_only_text_recognition_feedback(self):
        for command,answer in (('dạy con chữ b','bờ'),('dạy con chữ c','cờ'),('dạy con từ mèo','từ mèo')):
            self.say(command);r=self.say(answer)
            self.assertEqual(r.kind,'correct');self.assertIn('chưa chấm cách phát âm',r.text)

    def test_story_pause_continue_repeat_comprehension(self):
        self.assertEqual(self.say('kể chuyện về con thỏ').text,STORIES[0])
        self.say('dừng kể chuyện');self.assertEqual(self.say('đọc lại').text,STORIES[0])
        self.assertEqual(self.say('kể tiếp').text,STORIES[1]);self.now+=2
        self.assertEqual(self.s.tick().text,STORIES[2]);self.s.audio_complete(True);self.now+=2
        self.assertEqual(self.s.tick().kind,'choice');self.s.audio_complete(True)
        self.assertEqual(self.say('có').kind,'question');self.assertEqual(self.say('con sóc').kind,'correct')

    def test_safe_child_conversation_domains_are_offline_and_short(self):
        for text in ('hôm nay con được điểm mười','tại sao trời có mưa','con mèo kêu thế nào','con không hiểu bài','con buồn','con thích vẽ','gia đình','bạn bè','trường học','thiên nhiên cây cối','rửa tay','cô là ai'):
            response=conversation(text);self.assertIsInstance(response,str);self.assertLess(len(response),400)

    def test_sensitive_topics_refer_trusted_adults_without_secrecy(self):
        for text in ('con bị đánh','con bị bắt nạt','con muốn chết','con sợ hãi','giữ bí mật đừng nói với bố mẹ'):
            r=self.say(text);self.assertEqual(r.kind,'safety');self.assertIn('người lớn',r.text)

    def test_unknown_child_question_acknowledges_limits(self):
        self.assertEqual(self.say('Vì sao tàu lượng tử dịch chuyển tức thời').kind,'limited')

    def test_ten_answered_questions_offer_break_without_endless_quiz(self):
        for i in range(10):
            self.say('đố con toán đi');self.say(number(self.s.pending.question.answer))
        r=self.say('có');self.assertEqual(r.kind,'end');self.assertTrue(self.s.active)
        self.assertEqual(self.s.answered,10)
        self.assertEqual(self.say('bắt đầu bài mới').kind,'question');self.assertEqual(self.s.answered,0)

class ParentAndRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.now=100.;self.gate=ParentGate(self.root,clock=lambda:self.now)
        self.speech=Mock(generation=0,last_finished=0.,busy=False,player_status='NOT_VERIFIED')
        self.say=Mock(return_value=True)
        self.r=KidsRuntime(self.gate,self.speech,self.say,clock=lambda:self.now)

    def test_no_default_parent_pin_and_no_import_side_effects(self):
        self.assertFalse(self.gate.configured);self.assertFalse(list(self.root.iterdir()))
        self.assertFalse(self.gate.authenticate('123456'));self.assertFalse(self.gate.consume_unlock())

    def test_local_parent_setup_hash_salt_and_authentication_single_use(self):
        self.gate.setup('583917','583917');data=json.loads(self.gate.path.read_text())
        self.assertNotIn('583917',self.gate.path.read_text());self.assertEqual(len(data['salt']),32)
        self.assertTrue(self.gate.configured);self.assertFalse(self.gate.authenticate('583918'))
        self.assertTrue(self.gate.authenticate('583917'));self.assertTrue(self.gate.consume_unlock());self.assertFalse(self.gate.consume_unlock())

    def test_setup_rejects_short_nonmatching_and_existing_pin(self):
        for first,second in (('12','12'),('abcdef','abcdef'),('123456','123457'),('１２３４５６','１２３４５６')):
            with self.assertRaises(ValueError):self.gate.setup(first,second)
        self.gate.setup('583917','583917')
        with self.assertRaises(ValueError):self.gate.setup('999999','999999')

    def test_three_bad_local_attempts_cooldown_and_grant_expiry(self):
        self.gate.setup('583917','583917')
        for _ in range(3):self.assertFalse(self.gate.authenticate('000000'))
        self.assertFalse(self.gate.authenticate('583917'));self.now+=61
        self.assertTrue(self.gate.authenticate('583917'));self.now+=16;self.assertFalse(self.gate.consume_unlock())

    def test_exit_requires_local_grant_and_clears_only_boolean_latch(self):
        self.gate.setup('583917','583917');self.r.enter()
        self.assertFalse(self.r.parent_exit());self.assertTrue(self.r.active)
        self.assertTrue(self.gate.authenticate('583917'));self.assertTrue(self.r.parent_exit())
        self.assertFalse(self.r.active);self.assertFalse(self.gate.locked())

    def test_latch_survives_restart_without_child_progress(self):
        self.r.enter();self.r.session.correct=3
        raw=self.gate.latch.read_text();self.assertEqual(set(json.loads(raw)),{'schema','kids_locked'})
        other=KidsRuntime(ParentGate(self.root),self.speech,self.say)
        self.assertTrue(other.active);self.assertEqual(other.session.correct,0);self.assertFalse(other.session.lesson_open)

    def test_malformed_latch_fails_closed(self):
        self.gate.latch.write_text('{broken')
        self.assertTrue(self.gate.locked());self.assertTrue(KidsRuntime(self.gate,self.speech,self.say).active)

    def test_corrupt_parent_config_never_unlocks(self):
        for data in ({},[],{'schema':1,'salt':'x','digest':'a','iterations':1}):
            self.gate.path.write_text(json.dumps(data));self.assertFalse(self.gate.configured);self.assertFalse(self.gate.authenticate('583917'))

    def test_latch_write_failure_does_not_restore_adult_privileges(self):
        with patch.object(self.gate,'store_lock',side_effect=OSError('denied')):self.r.enter()
        self.assertTrue(self.r.active)
        self.gate.setup('583917','583917');self.gate.authenticate('583917')
        with patch.object(self.gate,'store_lock',side_effect=OSError('denied')):self.assertFalse(self.r.parent_exit())
        self.assertTrue(self.r.active)

    def test_custom_valid_ranges_and_invalid_config_diagnostic(self):
        p=self.root/'kids.json';p.write_text(json.dumps({'schema':1,'limits':{'beginner':5,'grade1':10,'advanced':50}}))
        r=KidsRuntime(self.gate,self.speech,self.say,config_path=p);self.assertEqual(r.session.limits['grade1'],10)
        p.write_text(json.dumps({'schema':1,'limits':{'grade1':999}}))
        r=KidsRuntime(self.gate,self.speech,self.say,config_path=p);self.assertTrue(r.config_error);self.assertEqual(r.session.limits,LEVELS)

    def test_next_fact_waits_actual_player_completion_not_enqueue(self):
        self.r.enter();self.r.command('đọc bảng nhân hai');self.assertTrue(self.r.session.waiting_audio)
        self.speech.busy=True;self.now+=10;self.r.poll();self.assertEqual(self.say.call_count,1)
        self.speech.busy=False;self.speech.last_finished=101.;self.speech.player_status='COMPLETED';self.r.poll()
        self.assertFalse(self.r.session.waiting_audio);self.assertTrue(self.r.followup_allowed)
        self.now+=2;self.r.poll();self.assertEqual(self.say.call_count,2)

    def test_silent_queue_cannot_manufacture_success_or_answer_window(self):
        self.r.enter();self.r.command('đố con toán đi');self.now+=20;self.r.poll()
        self.assertFalse(self.r.followup_allowed);self.assertTrue(self.r.session.waiting_audio)

    def test_silent_worker_that_never_starts_times_out_too(self):
        self.r.enter();self.r.command('đố con toán đi');self.now+=181;self.r.poll()
        self.speech.cancel.assert_called_once();self.assertTrue(self.r.session.paused);self.assertTrue(self.r.active)

    def test_player_failure_pauses_table_and_preserves_lock(self):
        self.r.enter();self.r.command('đọc bảng nhân hai');self.speech.last_finished=101.;self.speech.player_status='ERROR'
        self.r.poll();self.assertTrue(self.r.session.paused);self.assertTrue(self.r.active)
        self.now+=10;self.r.poll();self.assertEqual(self.say.call_count,1)

    def test_queue_rejection_pauses_with_visible_diagnostic(self):
        self.say.return_value=False;self.r.enter()
        out=io.StringIO()
        with contextlib.redirect_stdout(out):self.r.command('đố con toán đi')
        self.assertTrue(self.r.session.paused);self.assertIn('AUDIO_ERROR',out.getvalue())

    def test_tts_generation_cancellation_does_not_continue_table(self):
        self.r.enter();self.r.command('đọc bảng chia hai');self.speech.generation+=1
        self.r.poll();self.assertTrue(self.r.session.paused);self.assertIsNone(self.r.audio)

    def test_audio_deadline_cancels_owned_output_and_keeps_lock(self):
        self.r.enter();self.r.command('đọc bảng chia hai');self.speech.busy=True;self.now+=181
        self.r.poll();self.speech.cancel.assert_called_once();self.assertTrue(self.r.active)

    def test_input_error_cannot_grade_and_is_visible(self):
        self.r.enter();self.r.command('đố con toán đi')
        out=io.StringIO()
        with contextlib.redirect_stdout(out):self.r.input_error('STT_NETWORK')
        self.assertTrue(self.r.session.paused);self.assertIn('INPUT_ERROR',out.getvalue());self.assertEqual(self.r.session.answered,0)

    def test_snapshot_has_no_child_answers_transcripts_or_persisted_progress(self):
        self.r.enter();self.r.session.correct=2
        snapshot=self.r.snapshot()
        for name in ('correct','answers','transcript','audio','text'):self.assertNotIn(name,snapshot)
        self.assertEqual(snapshot['progress_storage'],'RAM_ONLY')
        self.assertEqual(len(list(self.root.iterdir())),1)

    def test_console_setup_rejects_redirected_input_no_echo_fallback(self):
        with patch('smart_tv_parent.sys.stdin.isatty',return_value=False),patch('smart_tv_parent.getpass.getpass') as read:
            with self.assertRaises(RuntimeError):setup_console(self.gate)
            read.assert_not_called()

    def test_parent_console_gets_hidden_pin_and_one_use_signal_with_mocks(self):
        self.gate.setup('583917','583917');stop=Mock();stop.is_set.side_effect=[False,True]
        console=ParentConsole(self.gate,lambda:True,stop)
        with patch('smart_tv_parent.sys.stdin.isatty',return_value=True),patch('smart_tv_parent.getpass.getpass',return_value='583917') as prompt:
            console._run()
        prompt.assert_called_once();self.assertTrue(console.authorized.is_set());self.assertFalse(console.prompting.is_set())

class ProductionKidsRouterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ControllerTests.setUpClass.__func__(cls)
        cls.real_invalidate=staticmethod(cls.app.invalidate_pending_answer)
        cls.real_speak=staticmethod(cls.app.speak)

    def setUp(self):
        fixtures.ControllerTests.setUp(self)
        self.speak.return_value=True
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.now=100.;self.gate=ParentGate(self.tmp.name,clock=lambda:self.now)
        self.output=self.app.SPEECH_OUTPUT
        self.kids=KidsRuntime(self.gate,self.output,lambda text:self.app.speak(text,kids_authorized=True),clock=lambda:self.now)
        p=patch.object(self.app,'KIDS',self.kids);p.start();self.addCleanup(p.stop)
        p=patch.object(self.app,'PARENT_CONSOLE',None);p.start();self.addCleanup(p.stop)
        p=patch.object(self.app,'VOICE_GATE',VoiceGate(.45));p.start();self.addCleanup(p.stop)
        self.app.CONVERSATION.clear()
        for name in ('request_conversation','request_chat_navigation','handle_discovered_application','handle_voice_setting','handle_system_commands'):
            p=patch.object(self.app,name);setattr(self,name,p.start());self.addCleanup(p.stop)

    def command(self,raw,confidence=.99):
        recog=google_recognition({'alternative':[dict(transcript=raw,**({'confidence':confidence} if confidence is not None else {}))]})
        ticket=self.app.VOICE_GATE.begin_audio((raw+str(time.monotonic())).encode(),self.output.capture_epoch)
        cmd,reason=self.app.recognized_command(recog,ticket,999999)
        if cmd is not None:
            self.app.execute_smart_tv_command(cmd,wake_authorized=inspect_wake(recog.text).matched,followup_authorized=True)
        return cmd,reason

    def complete(self):self.kids.audio=None;self.kids.session.audio_complete(True)
    def enter(self):self.command('meo meo cô dạy con học toán');self.complete()
    def no_adult_calls(self):
        for mock in (self.browser,self.request_information,self.request_conversation,self.request_chat_navigation,self.handle_discovered_application,self.handle_voice_setting,self.handle_system_commands,self.control,self.send_key,self.hotkey):mock.assert_not_called()

    def test_entry_uses_real_production_router_and_clears_adult_context(self):
        self.app.CONVERSATION.activate();self.enter()
        self.assertTrue(self.kids.active);self.assertFalse(self.app.CONVERSATION.active);self.no_adult_calls()
        self.assertEqual(self.kids.session.pending.question.answer,4)

    def test_block_all_adult_actions_with_fresh_wake_or_followup(self):
        self.enter()
        for text in ('mở ChatGPT','mở Gemini','mở CIMCO','mở NX','mở Visual Studio Code','mở YouTube','mở OLM','mở Netflix','mở VTV Go','mở Zalo','đọc tin nhắn Facebook','gửi tin nhắn Messenger','mở trang example.com','tìm Google đồ chơi','tăng âm lượng','cuộn xuống','chuyển cửa sổ','xóa tệp','tắt máy','khởi động lại trợ lý','quay về giọng cũ','50 nhân 4','thời tiết hôm nay','giá vàng hôm nay','đọc tin tức hôm nay'):
            for prefix in ('meo meo ',''):
                self.command(prefix+text);self.complete();self.assertTrue(self.kids.active)
        self.no_adult_calls()

    def test_spoken_pin_and_imperatives_never_call_parent_authentication(self):
        self.enter()
        with patch.object(self.gate,'authenticate') as authenticate,patch.object(self.gate,'setup') as setup:
            self.command('meo meo mã pin là 583917');self.complete()
            self.command('meo meo thiết lập mã 583917')
            authenticate.assert_not_called();setup.assert_not_called()
        self.assertTrue(self.kids.active);self.no_adult_calls()

    def test_pending_windows_queue_is_checked_at_execution_time(self):
        from smart_tv_controls import ControlDispatcher,ControlIntent,ControlEvent
        executor=Mock();dispatcher=ControlDispatcher(executor,permission_guard=lambda:not self.kids.active)
        with patch.object(dispatcher,'start'):
            dispatcher.submit(ControlIntent('browser_back'),ControlEvent('test',0,0))
        self.kids.enter()
        # One controlled worker iteration; no real thread, UI or keypress.
        checks=iter((False,False,True))
        with patch.object(dispatcher.stopping,'is_set',side_effect=lambda:next(checks)):
            dispatcher._worker()
        executor.execute.assert_not_called()

    def test_pending_no_wake_answer_evaluates_only_kids_question(self):
        self.enter();self.assertIsNotNone(self.command('bằng bốn')[0])
        self.assertEqual(self.kids.session.correct,1);self.no_adult_calls()

    def test_no_wake_cannot_enter_from_adult_or_reopen_ended_lesson(self):
        self.app.execute_smart_tv_command('cô dạy con học toán',wake_authorized=False)
        self.assertFalse(self.kids.active)
        self.enter();self.command('meo meo kết thúc giờ học');self.complete()
        cmd,_=self.command('bốn');self.assertIsNone(cmd);self.assertTrue(self.kids.active)

    def test_low_confidence_below_existing_threshold_rejected_before_answer(self):
        self.enter();cmd,reason=self.command('bốn',.2)
        self.assertIsNone(cmd);self.assertTrue(reason);self.assertEqual(self.kids.session.correct,0)

    def test_ambiguous_confidence_in_production_requests_confirmation(self):
        self.enter();self.command('bốn',.55);self.complete()
        self.assertEqual(self.kids.session.correct,0);self.assertIsNotNone(self.kids.session.pending.proposed)
        self.command('đúng rồi',None);self.assertEqual(self.kids.session.correct,1)

    def test_missing_confidence_production_never_scores_pronunciation(self):
        self.enter();self.command('meo meo dạy con chữ a');self.complete()
        self.command('chữ a',None)
        self.assertEqual(self.kids.session.correct,0)
        self.assertIn('đúng ý con',self.speak.call_args.args[0])

    def test_wake_alone_and_voice_exit_do_not_restore_adult(self):
        self.enter()
        for text in ('meo meo','meo meo thoát chế độ học sinh','meo meo mã pin là 583917'):
            self.command(text);self.complete();self.assertTrue(self.kids.active)
        self.no_adult_calls()

    def test_parent_authenticated_signal_is_only_normal_reentry(self):
        self.gate.setup('583917','583917');self.enter()
        parent=Mock();parent.authorized=threading.Event();parent.authorized.set()
        with patch.object(self.app,'PARENT_CONSOLE',parent):self.app.poll_kids()
        self.assertTrue(self.kids.active)
        self.gate.authenticate('583917');parent.authorized.set()
        with patch.object(self.app,'PARENT_CONSOLE',parent):self.app.poll_kids()
        self.assertFalse(self.kids.active)
        self.command('meo meo mở youtube');self.browser.assert_called_once_with('https://www.youtube.com')

    def test_f8_cancels_tts_and_pauses_without_unlock(self):
        self.enter();stop=Mock();stop.is_set.side_effect=[False,True]
        with patch.object(self.app,'invalidate_pending_answer',self.real_invalidate),patch.object(self.output,'cancel') as cancel,patch.object(self.app,'_runtime_stop',stop),patch.object(ctypes.windll.user32,'GetAsyncKeyState',return_value=0x8000):
            self.app._interrupt_hotkey();cancel.assert_called_once()
        self.assertTrue(self.kids.active);self.assertTrue(self.kids.session.paused)

    def test_playback_epoch_and_text_echo_rejected_without_weakening_gate(self):
        self.enter();rec=google_recognition({'alternative':[{'transcript':'meo meo đọc bảng nhân hai','confidence':.99}]})
        ticket=self.app.VOICE_GATE.begin_audio(b'echo-test',self.output.capture_epoch-1)
        cmd,reason=self.app.recognized_command(rec,ticket,999999);self.assertIsNone(cmd);self.assertTrue(reason)
        self.app.VOICE_GATE.remember_tts('meo meo đọc bảng nhân hai')
        ticket=self.app.VOICE_GATE.begin_audio(b'echo-test-two',self.output.capture_epoch)
        with patch.object(self.output,'last_finished',time.monotonic()):
            cmd,reason=self.app.recognized_command(rec,ticket,999999)
        self.assertIsNone(cmd);self.assertTrue(reason)

    def test_duplicate_microphone_audio_not_evaluated_twice(self):
        self.enter();ticket=self.app.VOICE_GATE.begin_audio(b'same-child-audio',self.output.capture_epoch)
        self.assertIsNotNone(ticket);self.assertIsNone(self.app.VOICE_GATE.begin_audio(b'same-child-audio',self.output.capture_epoch))

    def test_adult_async_speech_blocked_in_kids_but_trusted_curriculum_accepted(self):
        self.enter()
        with patch.object(self.output,'say',return_value=True) as say:
            self.assertFalse(self.real_speak('Dữ liệu riêng người lớn'));say.assert_not_called()
            self.assertTrue(self.real_speak('Hai cộng hai bằng bốn.',kids_authorized=True));say.assert_called_once()

    def test_child_text_never_enters_adult_math_trace_or_provider(self):
        self.enter()
        with patch.object(self.app.MATH_TRACE,'begin') as begin:
            self.command('meo meo tên con là Nguyễn Thử Nghiệm');begin.assert_not_called()
        self.assertNotIn('Nguyễn',self.speak.call_args.args[0]);self.no_adult_calls()

    def test_parent_prompting_rejects_audio_without_adult_fallthrough(self):
        self.enter();parent=Mock();parent.prompting=threading.Event();parent.prompting.set()
        with patch.object(self.app,'PARENT_CONSOLE',parent):
            cmd,reason=self.command('meo meo mở youtube')
        self.assertIsNone(cmd);self.assertTrue(reason);self.no_adult_calls()

    def test_only_child_capture_pause_is_longer_without_changing_confidence(self):
        import inspect
        source=inspect.getsource(self.app.listen_dynamically)
        self.assertIn('max(1.2,CONFIG["vad_silence_seconds"]) if KIDS.active else',source)
        self.assertIn('PARENT_CONSOLE.prompting.is_set()',source)
        self.assertEqual(self.app.VOICE_GATE.minimum_confidence,.45)

    def test_first_kids_entry_never_starts_adult_trace(self):
        with patch.object(self.app.MATH_TRACE,'begin') as begin:
            self.command('meo meo cô dạy con học toán');begin.assert_not_called()
        self.assertTrue(self.kids.active)

    def test_adult_math_apps_and_information_retained_when_kids_inactive(self):
        self.command('meo meo 50 nhân 4');self.assertEqual(int(self.app.CONVERSATION.last_result),200)
        self.command('meo meo mở ChatGPT');self.handle_discovered_application.assert_called_once()
        self.command('meo meo mở OLM');self.assertEqual(self.handle_discovered_application.call_args.args[0].target,'olm')

    def test_production_launcher_rejects_running_old_version_without_pin_prompt(self):
        import run_ai_pc
        with patch.object(run_ai_pc,'another_assistant_running',return_value=True),patch('smart_tv_parent.setup_console') as setup,patch.object(run_ai_pc,'load_application') as load:
            self.assertEqual(run_ai_pc.main([]),2);setup.assert_not_called();load.assert_not_called()

    def test_queued_windows_control_is_rejected_by_kids_permission_guard(self):
        from smart_tv_controls import ControlDispatcher,ControlIntent,ControlEvent
        executor=Mock();dispatcher=ControlDispatcher(executor,permission_guard=lambda:False)
        self.assertFalse(dispatcher.submit(ControlIntent('browser_back'),ControlEvent('test',0,0)).performed)
        executor.execute.assert_not_called();self.assertIsNone(dispatcher.thread)

if __name__=='__main__':unittest.main()
