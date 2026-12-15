"""What Windows' error codes mean (windows_error_codes): the table's shape and the code parsing."""
import re
import unittest

import windows_error_codes as w


class TableTests(unittest.TestCase):
    def test_every_entry_has_a_symbol_and_a_one_line_meaning(self):
        for code, (symbol, meaning) in {**w.CODES, **w.EXIT_CODES}.items():
            self.assertRegex(symbol, r"^[A-Za-z][A-Za-z0-9_]+$", hex(code))
            self.assertTrue(meaning.endswith(".") and "\n" not in meaning and len(meaning) <= 160, hex(code))
            self.assertNotIn("\u2014", meaning)  # no em dash

    def test_hresults_are_32_bit_and_known_ones_are_there(self):
        self.assertTrue(all(0 < code <= 0xFFFFFFFF for code in w.CODES))
        for code, symbol in ((0x8024000B, "WU_E_CALL_CANCELLED"), (0x80242008, "WU_E_UH_OPERATIONCANCELLED"),
                             (0x800F0823, "CBS_E_NEW_SERVICING_STACK_REQUIRED"), (0x80070070, "ERROR_DISK_FULL"),
                             (0x8024002F, "WU_E_CALL_CANCELLED_BY_POLICY")):
            self.assertEqual(w.CODES[code][0], symbol)
        self.assertGreater(len([c for c in w.CODES if c >> 16 == 0x8024]), 240, "all documented WU_E_* codes")

    def test_the_ui_table_keys_codes_as_hex_and_exit_codes_as_decimal(self):
        table = w.table()
        self.assertEqual(table["codes"]["0x8024000B"], {"symbol": "WU_E_CALL_CANCELLED", "meaning": "The operation was cancelled."})
        self.assertTrue(all(re.fullmatch(r"0x[0-9A-F]{8}", key) for key in table["codes"]))
        self.assertEqual(table["exitCodes"]["1603"]["symbol"], "ERROR_INSTALL_FAILURE")
        self.assertIn("Microsoft", table["source"])


class ParseTests(unittest.TestCase):
    def test_codes_as_agents_and_windows_send_them(self):
        for value in ("0x8024000B", "0x8024000b", "8024000B", "-2145124341", -2145124341, 0x8024000B):
            self.assertEqual(w.parse_code(value), 0x8024000B, repr(value))

    def test_what_is_no_code(self):
        for value in (None, "", "Failed", "0x123456789", True, 1.5, "0xZZ", 2**33):
            self.assertIsNone(w.parse_code(value), repr(value))
        self.assertIsNone(w.hex_code(0))
        self.assertIsNone(w.hex_code("0x00000000"))
        self.assertEqual(w.hex_code(-2145124341), "0x8024000B")

    def test_describe(self):
        self.assertEqual(w.describe("0x80070005"), {"code": "0x80070005", "symbol": "E_ACCESSDENIED", "meaning": "Access denied."})
        self.assertIsNone(w.describe("0x8BADF00D"))
        self.assertIsNone(w.describe(None))


if __name__ == "__main__":
    unittest.main()
