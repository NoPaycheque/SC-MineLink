"""The OCR text-correction tables (app/ocrtext.py): one home for every misread the game's stylised fonts
cause, shared by the mining reader and the wallet reader (review finding R2 - a misread fixed in one module
used to stay broken in the other)."""
import unittest

from app import ocrtext as T


class CorrectionTableTests(unittest.TestCase):
    def test_fix_digits(self):
        self.assertEqual(T.fix_digits("2.ø2 SCU"), "2.02 SCU")
        self.assertEqual(T.fix_digits("13.e8% TITANIUM (ORE)"), "13.08% TITANIUM (ORE)")
        self.assertEqual(T.fix_digits("MEDIUM"), "MEDIUM")            # letters, not numbers: untouched

    def test_num(self):
        self.assertEqual(T.num("9,850"), 9850)
        self.assertEqual(T.num("9.850"), 9850)
        self.assertEqual(T.num("9.85"), 9.85)
        self.assertIsNone(T.num(""))

    def test_scu_amount(self):
        self.assertEqual(T.scu_amount("1,234"), 1234)
        self.assertEqual(T.scu_amount("1.234"), 1234)
        self.assertEqual(T.scu_amount("12,5"), 12.5)
        self.assertEqual(T.scu_amount("Ø.5"), 0.5)                    # the slashed zero translates

    def test_fee_digits(self):
        self.assertEqual(T.fee_digits("4.BH"), "4.8H")               # 8 read as B inside a number
        self.assertEqual(T.fee_digits("4-B8"), "4.88")               # ...and a dash between digits is a dot
        self.assertEqual(T.fee_digits("BEEF"), "BEEF")               # not inside numbers: untouched

    def test_zeros_for_letters(self):
        # applied by the caller to a matched digits-and-letters group only ('AUTO O' whole-string would
        # wrongly correct the O in AUTO): the helper itself just swaps the letters
        self.assertEqual(T.zeros_for_letters("O"), "0")
        self.assertEqual(T.zeros_for_letters("1o0"), "100")

    def test_both_readers_share_these_tables(self):
        # the R2 invariant: mining.py and wallet.py correct misreads with THIS module's tables, so a fix
        # here is a fix for both. If either grows a private correction again, this fails.
        from app import mining, wallet
        self.assertIs(mining.fix_digits, T.fix_digits)
        self.assertIs(mining.num, T.num)
        self.assertIs(mining.scu_amount, T.scu_amount)
        self.assertIs(wallet.GROUPED, T.GROUPED)
        self.assertIs(wallet.fee_digits, T.fee_digits)
        self.assertIs(wallet.zeros_for_letters, T.zeros_for_letters)


if __name__ == "__main__":
    unittest.main()