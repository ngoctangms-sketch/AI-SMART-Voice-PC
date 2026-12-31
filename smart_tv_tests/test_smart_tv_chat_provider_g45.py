import json
import threading
import time
import unittest
from unittest.mock import Mock,patch
from smart_tv_chat_provider import (GeminiProvider,JsonTransport,LimitedOfflineProvider,
                                    OllamaProvider,ProviderCancelled,ProviderError,make_provider)


class ProviderTests(unittest.TestCase):
    def test_no_provider_or_key_defaults_to_offline_without_network(self):
        transport=Mock()
        with patch('smart_tv_chat_provider.os.environ.get') as env:
            provider=make_provider({},transport=transport)
        self.assertIsInstance(provider,LimitedOfflineProvider)
        env.assert_not_called();transport.post.assert_not_called()

    def test_gemini_does_not_read_credentials_without_explicit_consents(self):
        for config in ({'conversation_provider':'gemini'},
                       {'conversation_provider':'gemini','conversation_external_text_consent':True}):
            with patch('smart_tv_chat_provider.os.environ.get') as env:
                self.assertIsInstance(make_provider(config),LimitedOfflineProvider)
            env.assert_not_called()

    def test_missing_model_or_key_does_not_require_payment_to_run(self):
        config={'conversation_provider':'gemini','conversation_external_text_consent':True,'conversation_external_usage_authorized':True}
        with patch.dict('os.environ',{'GEMINI_API_KEY':''}):
            self.assertIsInstance(make_provider(config),LimitedOfflineProvider)

    def test_local_cloud_named_model_is_not_mislabeled_as_local(self):
        for name in ('gpt:cloud','qwen-cloud','../cloud'):
            with self.assertRaises(ProviderError):OllamaProvider(name)

    def test_local_provider_checks_local_weights_before_sending_history(self):
        transport=Mock()
        transport.post.side_effect=[{'details':{'format':'gguf'}},{'message':{'content':'Câu trả lời tiếng Việt'}}]
        provider=OllamaProvider('local-existing:4b',transport)
        answer=provider.generate('câu hỏi',(('user','lịch sử cục bộ'),),deadline=time.monotonic()+5)
        self.assertEqual(answer,'Câu trả lời tiếng Việt')
        calls=transport.post.call_args_list
        self.assertEqual(calls[0].args[0],'http://127.0.0.1:11434/api/show')
        self.assertNotIn('lịch sử',json.dumps(calls[0].args[1],ensure_ascii=False))
        self.assertEqual(calls[1].args[0],'http://127.0.0.1:11434/api/chat')
        self.assertFalse(calls[1].args[1]['stream'])
        self.assertNotIn('pull',str(calls))

    def test_remote_ollama_metadata_refuses_history_and_cloud_inference(self):
        transport=Mock()
        transport.post.return_value={'details':{'format':'gguf'},'remote_host':'https://remote.example'}
        provider=OllamaProvider('existing-model',transport)
        with self.assertRaises(ProviderError):provider.generate('private question',(('user','private history'),),deadline=time.monotonic()+5)
        transport.post.assert_called_once()

    def test_gemini_current_text_requires_owner_authorization_and_no_history_by_default(self):
        with self.assertRaises(ProviderError):GeminiProvider('gemini-owner-selected','TEST_ONLY')
        transport=Mock()
        transport.post.return_value={'candidates':[{'content':{'parts':[{'text':'Xin chào'}]}}]}
        provider=GeminiProvider('gemini-owner-selected','TEST_ONLY',text_consent=True,usage_authorized=True,transport=transport)
        self.assertEqual(provider.generate('current permitted text',(('user','private old history'),),deadline=time.monotonic()+5),'Xin chào')
        args,kwargs=transport.post.call_args
        self.assertNotIn('TEST_ONLY',args[0])
        self.assertNotIn('private old history',json.dumps(args[1]))
        self.assertEqual(kwargs['headers']['x-goog-api-key'],'TEST_ONLY')

    def test_history_is_forwarded_only_with_separate_explicit_consent(self):
        transport=Mock()
        transport.post.return_value={'candidates':[{'content':{'parts':[{'text':'Xin chào'}]}}]}
        provider=GeminiProvider('gemini-owner-selected','TEST_ONLY',text_consent=True,usage_authorized=True,history_consent=True,transport=transport)
        provider.generate('current',(('user','owner permitted history'),),deadline=time.monotonic()+5)
        self.assertIn('owner permitted history',json.dumps(transport.post.call_args.args[1]))

    def test_cancel_before_request_never_contacts_a_provider(self):
        cancel=threading.Event();cancel.set()
        transport=Mock()
        provider=OllamaProvider('existing-model',transport)
        with self.assertRaises(ProviderCancelled):provider.generate('test',cancel=cancel,deadline=time.monotonic()+5)
        transport.post.assert_not_called()

    def test_timeout_before_request_is_safe_and_sanitized(self):
        transport=Mock()
        provider=OllamaProvider('existing-model',transport)
        with self.assertRaises(ProviderError):provider.generate('test',deadline=time.monotonic()-1)
        transport.post.assert_not_called()

    def test_invalid_model_responses_are_not_treated_as_valid_answers(self):
        for payload in ({},{'message':None},{'message':{'content':''}},{'message':{'content':'text','tool_calls':[{}]}}):
            transport=Mock()
            transport.post.side_effect=[{'details':{'format':'gguf'}},payload]
            with self.assertRaises(ProviderError):OllamaProvider('existing',transport).generate('test',deadline=time.monotonic()+5)

    def test_http_transport_rejects_unapproved_or_redirect_targets(self):
        transport=JsonTransport()
        for url in ('http://example.com/api','https://localhost/api','https://generativelanguage.googleapis.com.evil/api',
                    'http://user@127.0.0.1:11434/api/chat'):
            with self.assertRaises(ProviderError):transport.post(url,{},deadline=time.monotonic()+5)

    def test_http_transport_closes_connection_on_failure_without_leaking_details(self):
        connection=Mock()
        connection.connect.side_effect=TimeoutError('private token secret')
        with patch('smart_tv_chat_provider.http.client.HTTPConnection',return_value=connection):
            with self.assertRaises(ProviderError) as error:JsonTransport().post('http://127.0.0.1:11434/api/chat',{},deadline=time.monotonic()+1)
        self.assertNotIn('secret',str(error.exception))
        connection.close.assert_called_once()

    def test_http_transport_does_not_follow_redirect_or_read_error_body(self):
        connection=Mock();response=Mock(status=302)
        connection.getresponse.return_value=response
        with patch('smart_tv_chat_provider.http.client.HTTPConnection',return_value=connection):
            with self.assertRaises(ProviderError):JsonTransport().post('http://127.0.0.1:11434/api/chat',{},deadline=time.monotonic()+5)
        response.read1.assert_not_called();response.close.assert_called_once()

    def test_provider_output_length_is_bounded(self):
        transport=Mock()
        transport.post.side_effect=[{'details':{'format':'gguf'}},{'message':{'content':'a'*10000}}]
        self.assertEqual(len(OllamaProvider('existing',transport).generate('test',deadline=time.monotonic()+5)),1200)

    def test_http_json_success_has_bounded_timeout_and_closes_all_resources(self):
        connection=Mock();response=Mock(status=200)
        response.getheader.return_value='application/json; charset=utf-8'
        response.read1.side_effect=[b'{"message":',b'{"content":"ok"}}',b'']
        connection.getresponse.return_value=response
        with patch('smart_tv_chat_provider.http.client.HTTPConnection',return_value=connection) as constructor:
            result=JsonTransport().post('http://127.0.0.1:11434/api/chat',{'message':'private'},deadline=time.monotonic()+5)
        self.assertEqual(result['message']['content'],'ok')
        self.assertLessEqual(constructor.call_args.kwargs['timeout'],8)
        response.close.assert_called_once();connection.close.assert_called_once()

    def test_http_rejects_malformed_and_oversized_json_without_echoing_body(self):
        for chunks in ([b'private bad JSON',b''],[b'a'*65536,b'a'*65536,b'a']):
            connection=Mock();response=Mock(status=200)
            response.getheader.return_value='application/json'
            response.read1.side_effect=chunks
            connection.getresponse.return_value=response
            with patch('smart_tv_chat_provider.http.client.HTTPConnection',return_value=connection):
                with self.assertRaises(ProviderError) as error:JsonTransport().post('http://127.0.0.1:11434/api/chat',{},deadline=time.monotonic()+5)
            self.assertNotIn('private',str(error.exception));response.close.assert_called_once()

    def test_cancel_during_response_stops_reading_and_closes_socket(self):
        cancel=threading.Event()
        connection=Mock();response=Mock(status=200)
        response.getheader.return_value='application/json'
        def chunk(*args):cancel.set();return b'{'
        response.read1.side_effect=chunk
        connection.getresponse.return_value=response
        with patch('smart_tv_chat_provider.http.client.HTTPConnection',return_value=connection):
            with self.assertRaises(ProviderCancelled):JsonTransport().post('http://127.0.0.1:11434/api/chat',{},cancel=cancel,deadline=time.monotonic()+5)
        response.read1.assert_called_once();response.close.assert_called_once();connection.close.assert_called_once()

    def test_response_deadline_prevents_trickle_reads_from_running_forever(self):
        now=[100.]
        connection=Mock();response=Mock(status=200)
        response.getheader.return_value='application/json'
        def chunk(*args):now[0]=106.;return b'{'
        response.read1.side_effect=chunk
        connection.getresponse.return_value=response
        with patch('smart_tv_chat_provider.time.monotonic',side_effect=lambda:now[0]),patch('smart_tv_chat_provider.http.client.HTTPConnection',return_value=connection):
            with self.assertRaises(ProviderError):JsonTransport().post('http://127.0.0.1:11434/api/chat',{},deadline=105.)
        response.read1.assert_called_once();connection.close.assert_called_once()
