import threading
import time
import unittest
from unittest.mock import Mock
from smart_tv_input import RecognitionWorker,CaptureWorker


def wait_result(worker,timeout=2):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        result=worker.poll()
        if result is not None:return result
        time.sleep(.005)
    raise AssertionError('No worker result in bounded test')


class InputWorkerTests(unittest.TestCase):
    def test_one_request_per_utterance_with_no_parallel_stt(self):
        entered,release=threading.Event(),threading.Event()
        calls=[];active=[0];peak=[0]
        def recognize(audio):
            active[0]+=1;peak[0]=max(peak[0],active[0]);calls.append(audio)
            if audio=='first':entered.set();release.wait(2)
            active[0]-=1
            return audio
        worker=RecognitionWorker(recognize)
        try:
            worker.start();worker.submit('first','ctx1')
            self.assertTrue(entered.wait(1))
            worker.submit('superseded','ctx2');worker.submit('last','ctx3')
            self.assertLessEqual(worker.pending.qsize(),1)
            release.set();result=wait_result(worker)
            self.assertEqual(result.payload,'last');self.assertEqual(result.context,'ctx3')
            self.assertEqual(calls,['first','last']);self.assertEqual(peak[0],1)
        finally:release.set();self.assertTrue(worker.close())

    def test_submit_is_responsive_while_engine_is_blocked(self):
        entered,release=threading.Event(),threading.Event()
        def recognize(audio):entered.set();release.wait(2);return 'ok'
        worker=RecognitionWorker(recognize)
        try:
            worker.start();started=time.perf_counter();worker.submit('a',None)
            submit_ms=(time.perf_counter()-started)*1000
            self.assertTrue(entered.wait(1));self.assertLess(submit_ms,100)
            self.assertIsNone(worker.poll());worker.cancel();release.set()
            time.sleep(.03);self.assertIsNone(worker.poll())
        finally:release.set();self.assertTrue(worker.close())

    def test_network_error_is_not_retried_for_same_audio(self):
        recognize=Mock(side_effect=OSError('sensitive server text'))
        worker=RecognitionWorker(recognize)
        try:
            worker.start();worker.submit(b'audio',None)
            result=wait_result(worker)
            self.assertEqual(result.error,'STT_NETWORK');self.assertIsNone(result.payload)
            recognize.assert_called_once_with(b'audio')
            self.assertNotIn('sensitive',repr(result))
        finally:self.assertTrue(worker.close())

    def test_failure_does_not_kill_worker_and_next_request_succeeds(self):
        recognize=Mock(side_effect=[OSError(),{'ok':True}])
        worker=RecognitionWorker(recognize)
        try:
            worker.start();worker.submit('bad',None)
            self.assertTrue(wait_result(worker).error)
            worker.submit('good',None)
            self.assertEqual(wait_result(worker).payload,{'ok':True})
        finally:self.assertTrue(worker.close())

    def test_late_response_is_never_executed(self):
        clock=[0.]
        def recognize(audio):clock[0]+=6;return 'open browser'
        worker=RecognitionWorker(recognize,timeout=5,clock=lambda:clock[0])
        try:
            worker.start();worker.submit('a',None)
            result=wait_result(worker)
            self.assertEqual(result.error,'STT_TIMEOUT');self.assertIsNone(result.payload)
        finally:self.assertTrue(worker.close())

    def test_close_rejects_new_work(self):
        worker=RecognitionWorker(Mock())
        self.assertTrue(worker.close());self.assertIsNone(worker.submit('a',None))

    def test_queue_delay_and_recognition_share_one_deadline(self):
        clock = [0.]
        def recognize(audio):
            clock[0] += 3
            return 'mở YouTube'
        worker = RecognitionWorker(recognize, timeout=5, clock=lambda: clock[0])
        try:
            worker.submit('audio', 'context')
            clock[0] = 3
            worker.start()
            result = wait_result(worker)
            self.assertEqual(result.error, 'STT_TIMEOUT')
            self.assertIsNone(result.payload)
        finally:
            self.assertTrue(worker.close())

    def test_expired_queue_entry_reports_timeout_without_network_call(self):
        clock=[0.];recognize=Mock()
        worker=RecognitionWorker(recognize,clock=lambda:clock[0])
        try:
            worker.submit('expired',None);clock[0]=6;worker.start()
            self.assertEqual(wait_result(worker).error,'STT_TIMEOUT')
            recognize.assert_not_called()
        finally:self.assertTrue(worker.close())

    def test_result_waiting_for_dispatch_also_expires(self):
        clock = [0.]
        worker = RecognitionWorker(lambda audio: 'mở YouTube', timeout=5, clock=lambda: clock[0])
        try:
            worker.start()
            worker.submit('audio', None)
            worker.pending.join()
            clock[0] = 6
            result = worker.poll()
            self.assertEqual(result.error, 'STT_TIMEOUT')
            self.assertIsNone(result.payload)
        finally:
            self.assertTrue(worker.close())

    def test_capture_stops_and_closes_owned_listener(self):
        entered,closed=threading.Event(),threading.Event()
        def listen(stop):
            entered.set();stop.wait(1);closed.set();return None
        worker=CaptureWorker(listen,Mock())
        worker.start();self.assertTrue(entered.wait(1))
        self.assertTrue(worker.close());self.assertTrue(closed.is_set())

    def test_capture_recovery_is_bounded_even_when_reopen_appears_successful(self):
        errors=[];recover=Mock()
        worker=CaptureWorker(Mock(side_effect=OSError()),recover,errors.append)
        # Fake event permits testing backoff without sleeping or opening devices.
        worker.stop=Mock();worker.stop.is_set.return_value=False;worker.stop.wait.return_value=False
        worker._run()
        self.assertEqual(recover.call_count,3)
        self.assertEqual(worker.recovery_attempts,3)
        self.assertEqual(worker.stop.wait.call_args_list[0].args,(.5,))

    def test_capture_drops_old_waiting_audio_instead_of_growing_queue(self):
        finished=threading.Event();counter=[0]
        worker=None
        def listen(stop):
            counter[0]+=1
            if counter[0]>4:stop.set();finished.set();return None
            return counter[0]
        worker=CaptureWorker(listen,Mock())
        try:
            worker.start();self.assertTrue(finished.wait(1))
            self.assertEqual(worker.results.qsize(),1);self.assertEqual(worker.poll(),4)
        finally:self.assertTrue(worker.close())
