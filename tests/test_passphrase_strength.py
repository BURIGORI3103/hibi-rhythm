"""2026-12-02 全体レビュー #12：公開される暗号文を守るため、弱い合言葉をビルドでも公開前検査でも断る。合成の値だけを使う。"""
import tempfile
import unittest
from datetime import date
from pathlib import Path

from pipeline import encrypt
from pipeline.config import MIN_PASSPHRASE_LENGTH


class PassphraseStrengthTests(unittest.TestCase):
    def test_weak_passphrases_are_rejected(self):
        for weak in ("short", "aaaaaaaaaaaaaaaa", "abababababababab", "abcabcabcabcabc", "abcdefghijklmnop",
                     "9876543210987", "１２３４５６７８９０１２", "aAaAaAbBbBbB"):
            with self.subTest(weak=weak):
                self.assertIsNotNone(encrypt.passphrase_problem(weak, MIN_PASSPHRASE_LENGTH))

    def test_reasonable_passphrase_is_accepted(self):
        for strong in ("synthetic-river-lamp-42", "合成の合言葉ふゆのそら７"):
            with self.subTest(strong=strong):
                self.assertIsNone(encrypt.passphrase_problem(strong, MIN_PASSPHRASE_LENGTH))

    def test_reason_does_not_include_the_passphrase(self):
        problem = encrypt.passphrase_problem("zzzzzzzzzzzzzz", MIN_PASSPHRASE_LENGTH)
        self.assertNotIn("zzz", problem)

    def test_deploy_inspection_refuses_weak_passphrase(self):
        from pipeline.deploy import inspect
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(RuntimeError) as caught:
                inspect(Path(folder), "aaaaaaaaaaaaaaaa", date(2026, 11, 11))
        self.assertIn("弱すぎる", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
