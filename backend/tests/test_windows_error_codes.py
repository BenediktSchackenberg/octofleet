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


class MicrosoftCodesTests(unittest.TestCase):
    """data/windows-error-codes.tsv: values copied from learn.microsoft.com (system-error-codes, com-error-codes,
    WinHTTP error messages), not from the file."""

    def test_the_file_is_well_formed_and_names_its_source(self):
        lines = w.DATA_FILE.read_text(encoding="utf-8").splitlines()
        self.assertIn("creativecommons.org/licenses/by/4.0", "\n".join(lines[:5]))
        rows = [line for line in lines if not line.startswith("#")]
        for row in rows:
            self.assertRegex(row, r"^0x[0-9A-F]{8}\t[A-Za-z][A-Za-z0-9_]+(\t[^\t\x00-\x1f]+)?$")
        self.assertEqual(len(rows), len(w.microsoft_codes()), "no code twice")
        self.assertGreater(len(rows), 7000)

    def test_documented_codes(self):
        for code, symbol, meaning in (
                (1460, "ERROR_TIMEOUT", "This operation returned because the timeout period expired."),
                (5029, "ERROR_CLUSTERLOG_CORRUPT", "The cluster log is corrupt."),
                (12175, "ERROR_WINHTTP_SECURE_FAILURE", "")):
            self.assertEqual(w.microsoft_codes()[code], (symbol, meaning))

    def test_only_the_values_windows_uses(self):
        """winerror.h has E_* also as 0x80000001-0x80000009, for other platforms: an exit code 0x80000003 of a crashed
        program (STATUS_BREAKPOINT) must not read "One or more arguments are invalid"."""
        for code in range(0x80000001, 0x8000000A):
            self.assertIsNone(w.describe(code), hex(code))
        for code, symbol in ((0x80070057, "E_INVALIDARG"), (0x80240067, "WU_E_FEATURE_CONTAINMENT_NOT_ENABLED"),
                             (0x8024202C, "WU_E_UH_COMMIT_FAILED"), (0x87AF1D0A, "SQLITE_E_IOERR_BEGIN_ATOMIC")):
            self.assertEqual(w.microsoft_codes()[code][0], symbol)

    def test_a_win32_error_as_hresult(self):
        self.assertEqual(w.describe("0x800713A5"),
                         {"code": "0x800713A5", "symbol": "ERROR_CLUSTERLOG_CORRUPT", "meaning": "The cluster log is corrupt."})

    def test_our_own_wording_wins_and_its_symbols_are_microsofts(self):
        self.assertEqual(w.describe("0x80070070")["meaning"], w.CODES[0x80070070][1])
        # one code can have several names (0x80072EE2: ERROR_INTERNET_TIMEOUT, WININET_E_TIMEOUT): our symbol must
        # be one the headers know; CBS_E_* and PSFX_E_* are in no public header
        symbols = {symbol for symbol, _ in w.microsoft_codes().values()}
        alias = {"ERROR_INTERNET_TIMEOUT", "ERROR_INTERNET_NAME_NOT_RESOLVED", "ERROR_INTERNET_CANNOT_CONNECT",
                 "ERROR_INTERNET_CONNECTION_ABORTED",
                 "BG_E_HTTP_ERROR_404"}  # HTTP_E_STATUS_NOT_FOUND in winerror.h; the BITS documentation has this name
        unknown = {s for s, _ in {**w.CODES, **w.EXIT_CODES}.values()
                   if s not in symbols and s not in alias and s != "ERROR_SUCCESS" and not s.startswith(("CBS_E_", "PSFX_E_"))}
        self.assertEqual(unknown, set())

    def test_exit_codes_only_of_windows_installer(self):
        codes = w.installer_exit_codes()
        self.assertEqual(codes[1612][0], "ERROR_INSTALL_SOURCE_ABSENT")
        self.assertEqual(codes[1603], w.EXIT_CODES[1603])
        self.assertNotIn(1, codes)
        self.assertNotIn(5, codes)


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
        self.assertIsNone(w.describe(0))
        self.assertIsNone(w.describe(None))


if __name__ == "__main__":
    unittest.main()
