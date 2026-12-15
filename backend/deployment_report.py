"""What an agent reports for a deployment on a node (POST /nodes/{id}/deployments/{id}/status).

The Windows agent writes its JSON in snake_case (`exit_code`, `error_message`); the route read only camelCase
(`exitCode`, `errorMessage`), so a failed deployment never showed its exit code or error. Both spellings are read,
camelCase first.
"""

STATUSES = ("pending", "downloading", "installing", "success", "failed", "skipped")


def _field(data: dict, camel: str, snake: str):
    value = data.get(camel)
    return data.get(snake) if value is None else value


def report_fields(data: dict) -> tuple:
    """(exit_code, output, error_message) from the agent's report. An exit code that is not a whole 32-bit number
    is dropped (None) rather than failing the report - the status still counts."""
    exit_code = _field(data, "exitCode", "exit_code")
    if isinstance(exit_code, bool) or not isinstance(exit_code, int):
        try:
            exit_code = int(exit_code) if isinstance(exit_code, str) and exit_code.strip() else None
        except ValueError:
            exit_code = None
    if exit_code is not None and 2**31 <= exit_code < 2**32:
        exit_code -= 2**32  # an unsigned Windows code (0x80070643) as the signed value the column holds
    if exit_code is not None and not -2**31 <= exit_code < 2**31:
        exit_code = None
    output = _field(data, "output", "output")
    error_message = _field(data, "errorMessage", "error_message")
    return (exit_code,
            output if isinstance(output, str) else None,
            error_message if isinstance(error_message, str) else None)
