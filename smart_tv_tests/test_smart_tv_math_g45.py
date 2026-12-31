import ast
from decimal import Decimal
from pathlib import Path
import unittest
from unittest.mock import patch
from smart_tv_math import calculate,is_math_intent


class VietnameseMathTests(unittest.TestCase):
    def test_all_requested_examples(self):
        examples=[('5 nhân 5 bằng bao nhiêu','25'),('5*5 bằng bao nhiêu','25'),('125 cộng 375','500'),
                  ('1000 chia 4','250'),('25 phần trăm của 800 là bao nhiêu','200'),
                  ('căn bậc hai của 144','12'),('2 mũ 10','1024'),
                  ('mở ngoặc 5 cộng 3 đóng ngoặc nhân 2','16'),('1 phẩy 5 nhân 10','15')]
        for phrase,value in examples:
            with self.subTest(phrase=phrase):
                answer=calculate(phrase)
                self.assertIsNotNone(answer);self.assertFalse(answer.error,answer.spoken)
                self.assertEqual(answer.value,Decimal(value))
                self.assertIn(value,answer.spoken)

    def test_spoken_integer_words(self):
        for phrase,value in [('năm nhân năm','25'),('một trăm hai mươi lăm cộng ba trăm bảy mươi lăm','500'),
                             ('một nghìn không trăm linh năm trừ năm','1000'),('hai mũ mười','1024')]:
            self.assertEqual(calculate(phrase).value,Decimal(value))

    def test_symbols_precedence_and_right_associative_power(self):
        for phrase,value in [('2+3*4','14'),('(2+3)*4','20'),('2^3^2','512'),('10÷4','2.5'),('3×4','12'),('5x5','25'),('-2^2','-4'),('(-2)^2','4')]:
            self.assertEqual(calculate(phrase).value,Decimal(value),phrase)

    def test_decimal_arithmetic_is_exact_for_base_ten(self):
        self.assertEqual(calculate('0.1+0.2').value,Decimal('0.3'))
        self.assertEqual(calculate('1,5 nhân 10').value,Decimal('15'))
        self.assertEqual(calculate('một phẩy hai năm nhân bốn').value,Decimal('5.00'))

    def test_negative_numbers_and_negative_exponents(self):
        self.assertEqual(calculate('âm năm cộng hai').value,Decimal('-3'))
        self.assertEqual(calculate('2 mũ âm 3').value,Decimal('0.125'))

    def test_percent_is_not_modulo_or_implicit_multiplication(self):
        self.assertEqual(calculate('25% của 800').value,Decimal(200))
        self.assertEqual(calculate('tính 25%').value,Decimal('.25'))
        self.assertTrue(calculate('25%800').error)

    def test_filler_punctuation_and_stt_sqrt_two(self):
        self.assertEqual(calculate('Hãy tính giúp anh 5 cộng 3 bằng bao nhiêu?').value,Decimal(8))
        self.assertEqual(calculate('căn bậc 2 của 144.').value,Decimal(12))
        self.assertEqual(calculate('giúp anh tính 5 x 5').value,Decimal(25))
        self.assertEqual(calculate('tính: 5+3').value,Decimal(8))

    def test_ambiguous_thousands_separator_and_number_words_are_rejected(self):
        self.assertTrue(calculate('1.000 cộng 2').error)
        self.assertTrue(calculate('tính hai ba').error)
        self.assertEqual(calculate('1 phẩy 000 cộng 2').value,Decimal(3))

    def test_division_by_zero_and_undefined_operations(self):
        for phrase in ('5/0','0^0','0^-1','căn bậc hai của âm 4'):
            self.assertTrue(calculate(phrase).error,phrase)

    def test_malformed_and_unsupported_math(self):
        for phrase in ('5+','5**2','(2+3','2+3)','tính sin 45','4^0.5','tính nan','tính inf'):
            self.assertTrue(calculate(phrase).error,phrase)

    def test_expression_resources_are_bounded(self):
        for phrase in ('10^100','2^1000000','('*13+'2+3'+')'*13,'1+'*200+'1','tính '+'9'*80):
            self.assertTrue(calculate(phrase).error,phrase)

    def test_no_code_or_shell_execution_on_adversarial_text(self):
        with patch('subprocess.Popen') as process,patch('webbrowser.open') as browser:
            for phrase in ("5+__import__('os').system('calc')",'tính open(secret)','tính 2; shutdown /s','tính lambda:1','tính [1][0]'):
                self.assertTrue(calculate(phrase).error,phrase)
        process.assert_not_called();browser.assert_not_called()
        tree=ast.parse(Path(__file__).resolve().parents[1].joinpath('smart_tv_math.py').read_text(encoding='utf-8'))
        self.assertFalse(any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in {'eval','exec','compile'} for n in ast.walk(tree)))

    def test_followup_references_are_explicit_and_need_a_previous_result(self):
        self.assertTrue(calculate('cộng thêm 10').error)
        first=calculate('5*5').value
        second=calculate('cộng thêm 10',first)
        third=calculate('nhân đôi kết quả đó',second.value)
        self.assertEqual(second.value,Decimal(35));self.assertEqual(third.value,Decimal(70))
        self.assertEqual(calculate('số vừa rồi trừ đi 20',third.value).value,Decimal(50))

    def test_non_math_commands_are_not_consumed(self):
        for phrase in ('mở YouTube','mở Zalo tìm Sang Nguyễn','thời tiết hôm nay','chào buổi sáng','25 tin tức mới'):
            self.assertFalse(is_math_intent(phrase),phrase)
            self.assertIsNone(calculate(phrase))

    def test_irrational_result_is_labelled_approximate(self):
        answer=calculate('căn bậc hai của 2')
        self.assertFalse(answer.error)
        self.assertIn('xấp xỉ',answer.spoken)

    def test_tiny_nonzero_result_is_not_spoken_as_zero(self):
        answer=calculate('10^-20')
        self.assertFalse(answer.error)
        self.assertEqual(answer.value,Decimal('1e-20'))
        self.assertIn('mũ âm 20',answer.spoken)
