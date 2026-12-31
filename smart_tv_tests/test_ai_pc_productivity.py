"""Productivity safety/regression tests. Data only in temp dirs; no microphone/network."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import json,os,sqlite3,tempfile,unittest
from ai_pc_organizer import Organizer,VIETNAM,amount,key,parse_time,reminder_request
from ai_pc_local_files import LocalFiles,reparse
from ai_pc_productivity import Productivity,intent,punctuation
import test_smart_tv_controller as fixtures

NOW=datetime(2026,10,27,8,0,tzinfo=VIETNAM)


class TimeTests(unittest.TestCase):
    def test_relative_and_spoken_numbers(self):
        for phrase,seconds in [('sau 20 phút',1200),('hai mươi phút nữa',1200),('sau 1 giờ',3600),('sau mười giây',10)]:
            with self.subTest(phrase=phrase):self.assertEqual((parse_time(phrase,NOW)-NOW).total_seconds(),seconds)

    def test_today_tomorrow_period_and_half_hour(self):
        for phrase,day,hour,minute in [('lúc 9 giờ',27,9,0),('lúc chín giờ rưỡi',27,9,30),('lúc 9 giờ tối',27,21,0),('lúc 07:15 ngày mai',28,7,15)]:
            due=parse_time(phrase,NOW);self.assertEqual((due.day,due.hour,due.minute),(day,hour,minute))

    def test_past_invalid_and_ambiguous_time_rejected(self):
        for phrase in ('lúc 7 giờ','lúc 25 giờ','lúc 9 giờ 61 phút','sau -5 phút','sau 0 giây','lúc 9','hôm nào','ngày mai lúc 9 giờ','sau 9999 giờ'):
            with self.subTest(phrase=phrase),self.assertRaises(ValueError):parse_time(phrase,NOW)

    def test_timezone_converts_from_utc(self):
        utc=NOW.astimezone(timezone.utc);self.assertEqual(parse_time('lúc 9 giờ',utc).hour,9)
        with self.assertRaises(ValueError):parse_time('lúc 9 giờ',datetime(2026,10,27,8))

    def test_reminder_sentence_both_orders(self):
        for text,content in [('nhắc anh uống nước lúc 9 giờ','uống nước'),('hẹn 20 phút nữa nghỉ giải lao','nghỉ giải lao'),('nhắc anh sau hai mươi phút uống Nước','uống Nước'),('nhắc tôi nghỉ sau 20 phút','nghỉ')]:
            with self.subTest(text=text):self.assertEqual(reminder_request(text,NOW)[0],content)

    def test_missing_content_or_time_rejected(self):
        for phrase in ('nhắc anh uống nước','nhắc anh lúc 9 giờ','hẹn 20 phút nữa'):
            with self.subTest(phrase=phrase),self.assertRaises(ValueError):reminder_request(phrase,NOW)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.store=Organizer(self.root)

    def test_import_constructor_does_not_create_data(self):self.assertFalse(self.store.path.exists())

    def reminder(self):return self.store.add_reminder('Uống nước',NOW+timedelta(minutes=20),NOW)

    def test_persistence_after_new_instance(self):
        identity=self.reminder();fresh=Organizer(self.root)
        self.assertEqual(fresh.reminders()[0]['id'],identity);self.assertEqual(fresh.reminders()[0]['state'],'pending')

    def test_future_is_not_delivered_and_due_is_queued_once(self):
        self.reminder();say=Mock(return_value=True)
        self.assertIsNone(self.store.deliver_due(NOW,say));say.assert_not_called()
        self.assertEqual(self.store.deliver_due(NOW+timedelta(minutes=20),say),1)
        self.assertIsNone(Organizer(self.root).deliver_due(NOW+timedelta(minutes=21),say))
        say.assert_called_once();self.assertEqual(self.store.reminders()[0]['state'],'queued')

    def test_queue_rejection_keeps_pending(self):
        self.reminder();self.assertIsNone(self.store.deliver_due(NOW+timedelta(minutes=30),lambda _:False))
        self.assertEqual(self.store.reminders()[0]['state'],'pending')

    def test_queue_exception_rolls_back(self):
        self.reminder()
        with self.assertRaises(OSError):self.store.deliver_due(NOW+timedelta(minutes=30),Mock(side_effect=OSError))
        self.assertEqual(self.store.reminders()[0]['state'],'pending')

    def test_concurrent_delivery_never_double_queues(self):
        self.reminder();say=Mock(return_value=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:Organizer(self.root).deliver_due(NOW+timedelta(minutes=20),say),range(4)))
        self.assertEqual(sum(r is not None for r in results),1);say.assert_called_once()

    def test_overdue_announces_actual_due_time(self):
        self.reminder();say=Mock(return_value=True);self.store.deliver_due(NOW+timedelta(hours=2),say)
        self.assertIn('đã đến hạn',say.call_args.args[0])

    def test_very_old_reminders_mark_missed_without_speaking(self):
        self.reminder();say=Mock(return_value=True);self.store.deliver_due(NOW+timedelta(days=2),say)
        say.assert_not_called();self.assertEqual(self.store.reminders()[0]['state'],'missed')

    def test_cancel_preserves_record_and_prevents_notification(self):
        identity=self.reminder();self.assertTrue(self.store.cancel(identity))
        say=Mock();self.store.deliver_due(NOW+timedelta(hours=1),say);say.assert_not_called()
        self.assertEqual(self.store.reminders()[0]['state'],'cancelled')

    def test_reschedule_and_content_edit(self):
        identity=self.reminder();self.assertTrue(self.store.reschedule(identity,NOW+timedelta(hours=1),NOW))
        self.assertTrue(self.store.edit_reminder(identity,'Nghỉ giải lao'))
        row=self.store.reminders()[0];self.assertEqual(row['text'],'Nghỉ giải lao');self.assertEqual(row['due'],(NOW+timedelta(hours=1)).timestamp())

    def test_cancelled_reminder_not_silently_reactivated(self):
        identity=self.reminder();self.store.cancel(identity)
        self.assertFalse(self.store.reschedule(identity,NOW+timedelta(hours=1),NOW));self.assertFalse(self.store.edit_reminder(identity,'new'))

    def test_corrupt_db_preserved(self):
        self.store.path.write_bytes(b'private bad database')
        with self.assertRaises(sqlite3.DatabaseError):self.store.reminders()
        self.assertEqual(self.store.path.read_bytes(),b'private bad database')

    def test_draft_preserves_case_unicode_punctuation_and_restart(self):
        identity=self.store.create_draft('Tên',"Xin chào Anh.\nHẹn gặp ở Thái Nguyên!")
        row=Organizer(self.root).draft(identity);self.assertEqual(row['body'],"Xin chào Anh.\nHẹn gặp ở Thái Nguyên!")

    def test_draft_appending_and_newline(self):
        identity=self.store.create_draft('Tên','Một dòng');self.store.append_draft(identity,'\n');self.store.append_draft(identity,'Dòng Hai')
        self.assertEqual(self.store.draft(identity)['body'],'Một dòng\nDòng Hai')

    def test_concurrent_edit_revision_guard(self):
        identity=self.store.create_draft('Tên','cũ');first=self.store.draft(identity)
        self.store.append_draft(identity,'mới')
        with self.assertRaises(ValueError):self.store.save_draft(identity,'ghi đè',first['revision'])
        self.assertEqual(self.store.draft(identity)['body'],'cũ mới')

    def test_draft_size_bound_keeps_old_data(self):
        identity=self.store.create_draft('Tên','cũ')
        with self.assertRaises(ValueError):self.store.save_draft(identity,'a'*20001,1)
        self.assertEqual(self.store.draft(identity)['body'],'cũ')

    def test_sql_like_content_is_plain_text(self):
        text="'; DROP TABLE reminders; --";self.reminder();identity=self.store.create_draft('SQL',text)
        self.assertEqual(self.store.draft(identity)['body'],text);self.assertEqual(len(self.store.reminders()),1)


class FileTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.allowed=self.root/'Documents';self.allowed.mkdir();self.outside=self.root/'Outside';self.outside.mkdir()
        (self.root/'ai_pc_productivity_config.json').write_text(json.dumps({'search_roots':[str(self.allowed)]}),encoding='utf-8')
        self.clock=Mock(return_value=0.);self.engine=LocalFiles(self.root,clock=self.clock)

    def file(self,name,text='document'):
        p=self.allowed/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,encoding='utf-8');return p

    def test_accent_insensitive_names_no_content_reads(self):
        self.file('Bản vẽ.pdf');self.file('Other.pdf','bản vẽ')
        with patch.object(Path,'read_bytes',side_effect=AssertionError('No content reads')):
            result,_=self.engine.search('ban ve')
        self.assertEqual([r.path.name for r in result],['Bản vẽ.pdf'])

    def test_only_scope_and_document_extensions(self):
        for name in ('A.pdf','A.exe','A.bat','A.lnk','A.url','A.ps1','A.docm'):self.file(name)
        (self.outside/'A.txt').write_text('outside')
        result,_=self.engine.search('A');self.assertEqual([r.path.suffix for r in result],['.pdf'])
        self.assertFalse(self.engine.allowed(self.outside/'A.txt'))

    def test_parent_escape_and_unc_rejected(self):
        (self.outside/'A.pdf').write_text('outside')
        self.assertFalse(self.engine.allowed(self.allowed/'..'/'Outside'/'A.pdf'))
        self.assertFalse(self.engine.allowed(Path(r'\\server\share\A.pdf')))

    def test_hidden_and_assistant_directories_excluded(self):
        self.file('.private/A.pdf');self.file('AI-PC/A.pdf');self.file('Visible A.pdf')
        result,_=self.engine.search('A');self.assertEqual(len(result),1)

    def test_bounded_search_reports_incomplete(self):
        for n in range(10):self.file('File '+str(n)+'.txt')
        result,truncated=self.engine.search('File',max_entries=2);self.assertTrue(truncated);self.assertLessEqual(len(result),2)

    def test_select_only_opens_one_verified_result(self):
        self.file('Bản vẽ 1.pdf');self.file('Bản vẽ 2.pdf');self.engine.search('bản vẽ');opener=Mock()
        result=self.engine.open_result(2,opener=opener);opener.assert_called_once_with(str(result.path))

    def test_open_needs_current_valid_selection(self):
        opener=Mock()
        with self.assertRaises(ValueError):self.engine.open_result(1,opener=opener)
        self.file('A.txt');self.engine.search('A');self.clock.return_value=91
        with self.assertRaises(ValueError):self.engine.open_result(1,opener=opener)
        opener.assert_not_called()

    def test_changed_file_is_not_opened(self):
        p=self.file('A.txt');self.engine.search('A');os.utime(p,ns=(1_000_000_000,2_000_000_000))
        with self.assertRaises(ValueError):self.engine.open_result(1,opener=Mock())

    def test_removed_scope_blocks_previously_selected_file(self):
        self.file('A.txt');self.engine.search('A')
        (self.root/'ai_pc_productivity_config.json').write_text('{"search_roots":[]}')
        with self.assertRaises(ValueError):self.engine.open_result(1,opener=Mock())

    def test_yesterday_uses_vietnam_date_and_modification_time(self):
        p=self.file('A.dwg');yesterday=(NOW-timedelta(days=1)).timestamp();os.utime(p,(yesterday,yesterday))
        self.file('B.txt')
        results,_=self.engine.search('hôm qua',drawing=True,now=NOW);self.assertEqual([r.path.name for r in results],['A.dwg'])

    def test_folder_search_does_not_open_automatically(self):
        (self.allowed/'Bài học').mkdir();results,_=self.engine.search('bai hoc',directories=True)
        self.assertEqual(len(results),1);self.assertTrue(results[0].directory)

    def test_missing_scope_is_not_home_directory_fallback(self):
        (self.root/'ai_pc_productivity_config.json').unlink()
        with self.assertRaises(ValueError):self.engine.search('A')

    def test_reparse_link_offline_cloud_and_hydrated_cloud(self):
        p=Mock();p.is_symlink.return_value=False
        for attrs,tag,blocked in [(0x400,0xA000000C,True),(0x1400,0x9000001A,True),(0x400,0x9000301A,False),(0,0,False)]:
            p.lstat.return_value=SimpleNamespace(st_file_attributes=attrs,st_reparse_tag=tag)
            self.assertEqual(reparse(p),blocked)


class ProductivityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.clock=Mock(return_value=10.);self.p=Productivity(self.root,clock=self.clock,now=lambda:NOW);self.say=Mock(return_value=True)

    def call(self,text,**kwargs):return self.p.handle(text,self.say,wake=kwargs.get('wake',True),locked=kwargs.get('locked',False))

    def test_unrelated_commands_stay_with_old_router(self):
        for text in ('mở Netflix','đọc tin tức','thời tiết hôm nay','50 nhân 4','tìm Google bản vẽ','mở YouTube'):
            self.assertIsNone(intent(text));self.assertFalse(self.call(text))

    def test_new_reminder_consumes_without_search(self):
        self.assertTrue(self.call('nhắc anh uống nước lúc 9 giờ'))
        self.assertEqual(len(self.p.organizer.reminders()),1)

    def test_no_wake_does_not_persist_new_note_or_reminder(self):
        for text in ('ghi chú bí mật','nhắc anh nghỉ sau 20 phút'):
            self.assertTrue(self.call(text,wake=False));self.assertFalse(self.p.organizer.path.exists())

    def test_invalid_reminder_does_not_fallthrough_to_search(self):
        self.assertTrue(self.call('nhắc anh uống nước'))
        self.assertFalse(self.p.organizer.path.exists());self.say.assert_called_once()

    def test_reminder_edit_cancel_and_list(self):
        self.call('nhắc anh uống nước lúc 9 giờ');self.call('sửa nhắc việc số một thành Nghỉ giải lao')
        self.assertEqual(self.p.organizer.reminders()[0]['text'],'Nghỉ giải lao')
        self.call('đổi nhắc việc số một sang lúc 10 giờ');self.call('đọc danh sách nhắc việc')
        self.assertIn('Nghỉ giải lao',self.say.call_args.args[0]);self.call('hủy nhắc việc số một')
        self.assertEqual(self.p.organizer.reminders()[0]['state'],'cancelled')

    def test_one_shot_note_and_dictated_punctuation(self):
        self.call('ghi chú Xin chào Anh dấu phẩy hẹn mai dấu chấm')
        self.assertEqual(self.p.organizer.drafts()[0]['body'],'Xin chào Anh, hẹn mai.')

    def test_dictation_treats_app_requests_as_text_and_no_tts_each_sentence(self):
        self.call('bắt đầu ghi chú');self.say.reset_mock()
        self.call('mở YouTube',wake=False);self.call('xuống dòng',wake=False);self.call('50 nhân 4',wake=False)
        self.say.assert_not_called();self.assertEqual(self.p.organizer.drafts()[0]['body'],'mở YouTube\n50 nhân 4')
        self.call('kết thúc ghi chú',wake=False);self.assertFalse(self.p.dictating)

    def test_dictation_times_out_and_preserves_saved_text(self):
        self.call('bắt đầu ghi chú');self.call('Câu đầu',wake=False);self.clock.return_value=101
        self.assertFalse(self.p.dictating);self.assertFalse(self.call('mở Netflix',wake=False))
        self.assertEqual(self.p.organizer.drafts()[0]['body'],'Câu đầu')

    def test_child_lock_stops_dictation_and_rejects_new_drafts(self):
        self.call('bắt đầu ghi chú');self.assertFalse(self.call('bí mật',locked=True,wake=False))
        self.assertFalse(self.p.dictating);self.assertEqual(self.p.organizer.drafts()[0]['body'],'')

    def test_append_and_replace_draft_are_local_only(self):
        self.call('ghi chú Một');self.call('thêm vào bản nháp số 1 Hai')
        self.assertEqual(self.p.organizer.draft(1)['body'],'Một Hai')
        self.call('sửa bản nháp số 1 Ba');self.assertEqual(self.p.organizer.draft(1)['body'],'Ba')

    def test_reminder_tick_is_blocked_by_busy_child_or_paused_state(self):
        with patch.object(self.p.organizer,'deliver_due') as deliver:
            self.p.tick(self.say,blocked=True);deliver.assert_not_called()
            self.p.tick(self.say);deliver.assert_called_once()
            self.p.tick(self.say);deliver.assert_called_once()

    def test_database_failure_is_consumed_without_private_error_text(self):
        with patch.object(self.p.organizer,'create_draft',side_effect=OSError('secret filename')):
            self.assertTrue(self.call('ghi chú nội dung'))
        self.assertNotIn('secret',self.say.call_args.args[0])

    def test_note_text_is_never_written_to_diagnostic_trace(self):
        from smart_tv_voice import diagnostic_text
        from smart_tv_routing_trace import approved_test
        self.assertFalse(approved_test('meo meo ghi chú riêng tư'));self.assertNotIn('riêng tư',diagnostic_text('meo meo ghi chú riêng tư'))


class RouterIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass();cls.app=fixtures.ControllerTests.app

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.p=Productivity(self.temp.name,now=lambda:NOW);self.patcher=patch.object(self.app,'PRODUCTIVITY',self.p)
        self.patcher.start();self.addCleanup(self.patcher.stop)
        self.guards=[]
        for name in ('speak','request_information','request_conversation','handle_web_command','handle_discovered_application','dispatch_control','invalidate_pending_answer'):
            p=patch.object(self.app,name,return_value=True);setattr(self,name,p.start());self.addCleanup(p.stop)
        for target,attr,value in ((self.app.KIDS.session,'active',False),(self.app.PARENT_GATE,'locked',Mock(return_value=False))):
            p=patch.object(target,attr,value);p.start();self.addCleanup(p.stop)

    def assert_no_external_routes(self):
        for name in ('request_information','request_conversation','handle_web_command','handle_discovered_application','dispatch_control'):getattr(self,name).assert_not_called()

    def test_reminder_routes_before_ai_or_google(self):
        self.assertTrue(self.app.execute_smart_tv_command('nhắc anh uống nước lúc 9 giờ'))
        self.assertEqual(len(self.p.organizer.reminders()),1);self.assert_no_external_routes()

    def test_draft_routes_before_math_and_app_discovery(self):
        self.app.execute_smart_tv_command('ghi chú 50 nhân 4')
        self.assertEqual(self.p.organizer.drafts()[0]['body'],'50 nhân 4');self.assert_no_external_routes()

    def test_local_search_and_selection_never_go_to_google(self):
        with patch.object(self.p.files,'search',return_value=([],False)) as search:
            self.app.execute_smart_tv_command('tìm bản vẽ hôm qua');search.assert_called_once()
        self.assert_no_external_routes()

    def test_dictation_preserves_commands_as_text_even_table_request(self):
        self.app.execute_smart_tv_command('bắt đầu ghi chú')
        for text in ('mở YouTube','đọc bảng nhân hai','50 nhân 4'):
            self.app.execute_smart_tv_command(text,wake_authorized=False)
        self.assertIn('đọc bảng nhân hai',self.p.organizer.drafts()[0]['body']);self.assert_no_external_routes()

    def test_child_active_never_uses_adult_productivity(self):
        with patch.object(self.app.KIDS.session,'active',True),patch.object(self.app,'route_kids',return_value=True) as kids:
            self.app.execute_smart_tv_command('ghi chú riêng tư');kids.assert_called_once()
        self.assertFalse(self.p.organizer.path.exists())

    def test_parent_latch_blocks_even_if_kids_runtime_not_yet_active(self):
        with patch.object(self.app.PARENT_GATE,'locked',return_value=True):self.app.execute_smart_tv_command('ghi chú riêng tư')
        self.assertFalse(self.p.organizer.path.exists());self.assert_no_external_routes()

    def test_without_wake_new_reminder_is_not_created(self):
        self.app.execute_smart_tv_command('nhắc anh nghỉ sau 20 phút',wake_authorized=False)
        self.assertFalse(self.p.organizer.path.exists());self.assert_no_external_routes()

    def test_wake_extraction_retains_note_case_and_punctuation(self):
        self.assertEqual(self.app.extract_command('Meo meo ghi chú Xin Chào Anh'),'ghi chú Xin Chào Anh')

    def test_dictation_admission_accepts_wake_free_text_only_during_session(self):
        from smart_tv_voice import Recognition,AudioTicket
        self.p.handle('bắt đầu ghi chú',self.speak,wake=True)
        recognition=Recognition('nội dung','',raw_text='Nội Dung')
        with patch.object(self.app.VOICE_GATE,'rejection',return_value=''),patch.object(self.app,'PARENT_CONSOLE',None):
            command,reason=self.app._admit_recognized_command(recognition,AudioTicket('test',0),0)
        self.assertEqual((command,reason),('Nội Dung',''))


if __name__=='__main__':unittest.main()
