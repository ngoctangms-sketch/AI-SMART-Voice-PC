"""Confirmed G45 gaps: text-only, no devices, accounts or network."""
from decimal import Decimal
import unittest
from smart_tv_math import calculate
from smart_tv_conversation import ConversationSession, is_conversation_intent


class ConfirmedG45Defects(unittest.TestCase):
    def test_all_required_g46_math_examples(self):
        for text,value in [('5 nhân 5 bằng bao nhiêu',25),('125 cộng 375',500),
                           ('15 phần trăm của 200',30),('căn bậc hai của 256',16),
                           ('2 mũ 8',256),('1 phẩy 25 nhân 4',5)]:
            with self.subTest(text=text):
                answer=calculate(text)
                self.assertIsNotNone(answer);self.assertFalse(answer.error)
                self.assertEqual(answer.value,Decimal(value))

    def test_chia_tiep_uses_the_current_result(self):
        answer=calculate('chia tiếp cho 5',Decimal(200))
        self.assertIsNotNone(answer)
        self.assertFalse(answer.error)
        self.assertEqual(answer.value,Decimal(40))

    def test_multiply_continue_and_subtract_continue(self):
        for text,value in [('nhân tiếp với 3',600),('trừ tiếp 60',140)]:
            with self.subTest(text=text):
                result=calculate(text,Decimal(200))
                self.assertIsNotNone(result)
                self.assertEqual(result.value,Decimal(value))

    def test_explicit_stop_conversation_is_recognized(self):
        session=ConversationSession()
        session.reply('chào buổi sáng',wake_authorized=True)
        result=session.reply('dừng trò chuyện',wake_authorized=True)
        self.assertEqual(result.kind,'cleared')
        self.assertFalse(session.active)

    def test_explain_more_is_conversational(self):
        self.assertTrue(is_conversation_intent('giải thích thêm'))
