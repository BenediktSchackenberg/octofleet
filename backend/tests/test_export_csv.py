"""CSV exports: formula cells are neutralised, the header is written also without rows, bad formats 400."""
import asyncio
import unittest

from fastapi import HTTPException

from routers.reports import _csv_cell, _export_format, _export_response


class CsvExportTests(unittest.TestCase):
    def test_formula_prefixes_get_an_apostrophe(self):
        for value in ("=HYPERLINK(1)", "+1", "-2+3", "@SUM(A1)", "\tx", "\rx"):
            self.assertEqual(_csv_cell(value), "'" + value)

    def test_plain_values_unchanged(self):
        for value in ("srv-01", "1.2.3", "", None, 5, -3, 1.5):
            self.assertEqual(_csv_cell(value), value)

    def test_format_checked(self):
        self.assertEqual(_export_format("CSV"), "csv")
        self.assertEqual(_export_format("json"), "json")
        for bad in ("xml", "", "csv;", None):
            with self.assertRaises(HTTPException) as ctx:
                _export_format(bad)
            self.assertEqual(ctx.exception.status_code, 400)

    def test_header_without_rows(self):
        response = _export_response("nodes", ["id", "hostname"], [], "csv")

        async def body():
            return "".join([chunk async for chunk in response.body_iterator])

        self.assertEqual(response.media_type, "text/csv; charset=utf-8")
        self.assertIn("filename=nodes.csv", response.headers["content-disposition"])
        self.assertEqual(asyncio.run(body()).strip(), "id,hostname")

    def test_json_is_the_rows(self):
        rows = [{"id": "1", "hostname": "=x"}]
        self.assertEqual(_export_response("nodes", ["id", "hostname"], rows, "json"), rows)


if __name__ == "__main__":
    unittest.main()
