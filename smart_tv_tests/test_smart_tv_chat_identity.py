"""An exact visible name alone cannot override an uncertain identity result."""
import threading
import time
import unittest
from unittest.mock import Mock, patch
from smart_tv_chat import ChatCandidate, ChatIntent, ChatNavigator, ChatOutcome
from smart_tv_chat_backend import WindowsChatBackend


class UncertainIdentityTests(unittest.TestCase):
    def test_only_explicit_complete_empty_results_mean_no_match(self):
        backend=WindowsChatBackend()
        for payload,expected in [({'status':'results','candidates':[]},'no_match'),
                                 ({'status':'identity_uncertain','candidates':[]},'identity_uncertain'),
                                 ({'status':'results'},'identity_uncertain')]:
            with self.subTest(payload=payload),patch.object(backend,'_run',return_value=payload):
                result=backend.search('zalo','Sang Nguyễn',threading.Event(),time.monotonic()+5)
            self.assertEqual(result.status,expected)

    def test_one_exact_name_with_uncertain_identity_still_requires_owner(self):
        backend=Mock()
        candidate=ChatCandidate('opaque','Sang Nguyễn',True)
        backend.open.return_value=ChatOutcome('ready')
        backend.search.return_value=ChatOutcome('identity_uncertain',(candidate,))
        navigator=ChatNavigator(backend)
        self.assertEqual(navigator.navigate(ChatIntent('search','zalo','Sang Nguyễn')).status,'choice_required')
        backend.open_conversation.assert_not_called()

    def test_explicit_owner_selection_can_confirm_the_uncertain_exact_match(self):
        backend=Mock()
        candidate=ChatCandidate('opaque','Sang Nguyễn',True)
        backend.open.return_value=ChatOutcome('ready')
        backend.search.return_value=ChatOutcome('identity_uncertain',(candidate,))
        backend.open_conversation.return_value=ChatOutcome('chat_opened')
        navigator=ChatNavigator(backend)
        navigator.navigate(ChatIntent('search','zalo','Sang Nguyễn'))
        self.assertEqual(navigator.navigate(ChatIntent('select',selection=1)).status,'chat_opened')
        backend.open_conversation.assert_called_once()

    def test_backend_keeps_uncertain_candidates_private_and_never_promotes_results(self):
        backend=WindowsChatBackend()
        payload={'status':'identity_uncertain','candidates':[{'name':'Sang Nguyễn','existing_conversation':True,'identity':{}}]}
        with patch.object(backend,'_run',return_value=payload):
            result=backend.search('zalo','Sang Nguyễn',threading.Event(),time.monotonic()+5)
        self.assertEqual(result.status,'identity_uncertain')
        self.assertEqual(len(result.candidates),1)
        self.assertNotIn('Sang Nguyễn',repr(result))
        self.assertEqual(result.message,'')
