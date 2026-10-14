"""Safe, offline regression checks for Vietnamese wake-word recognition."""
import unittest

from smart_tv_voice import extract_wake_command


class WakeWordRecognitionTests(unittest.TestCase):
    def test_tone_and_spacing_variants(self):
        for spoken in (
            "Meo meo mở YouTube",
            "Mèo mèo mở YouTube",
            "Méo méo mở YouTube",
            "Mẻo mẻo mở YouTube",
            "Mẹo mẹo mở YouTube",
            "Meomeo mở YouTube",
            "Mèo, mèo mở YouTube",
            "Mèo-mèo mở YouTube",
            "Này mèo mèo mở YouTube",
        ):
            with self.subTest(spoken=spoken):
                self.assertEqual(extract_wake_command(spoken), "mở youtube")

    def test_no_wake_word_no_command(self):
        for spoken in (
            "mở YouTube",
            "bật âm lượng",
            "đừng meo meo mở youtube",
            "meo meow mở youtube",
            "meo meofoo mở youtube",
            "",
        ):
            with self.subTest(spoken=spoken):
                self.assertIsNone(extract_wake_command(spoken))

    def test_no_middle_sentence_activation(self):
        self.assertIsNone(extract_wake_command("trong phim có câu meo meo mở youtube"))


if __name__ == "__main__":
    unittest.main()
