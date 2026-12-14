"""The agent's deployment report (deployment_report): the Windows agent writes snake_case, older callers camelCase."""
import deployment_report


def test_snake_case_from_the_windows_agent():
    assert deployment_report.report_fields(
        {"status": "failed", "exit_code": -1, "error_message": "The process cannot access the file"}) == \
        (-1, None, "The process cannot access the file")


def test_camel_case_still_read_and_first():
    assert deployment_report.report_fields({"exitCode": 1603, "errorMessage": "msi failed", "output": "log"}) == \
        (1603, "log", "msi failed")
    assert deployment_report.report_fields({"exitCode": 0, "exit_code": 5}) == (0, None, None)


def test_exit_codes():
    fields = deployment_report.report_fields
    assert fields({"exit_code": 0x80070643})[0] == 0x80070643 - 2**32  # unsigned Windows code -> signed column
    assert fields({"exit_code": "3010"})[0] == 3010
    for bad in ("x", "", True, 2**32, -2**31 - 1, 1.5, [1]):
        assert fields({"exit_code": bad})[0] is None, bad


def test_text_fields_only_as_text():
    assert deployment_report.report_fields({"error_message": {"x": 1}, "output": 5}) == (None, None, None)


def test_no_fields():
    assert deployment_report.report_fields({"status": "downloading"}) == (None, None, None)
