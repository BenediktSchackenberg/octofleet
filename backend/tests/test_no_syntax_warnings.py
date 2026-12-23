"""Every backend module compiles without a SyntaxWarning (an invalid escape such as "\\E" in a string or
docstring warns today and is meant to become a SyntaxError in a later Python)."""

import warnings
from pathlib import Path

BACKEND = Path(__file__).parents[1]


def test_every_module_compiles_without_syntax_warnings():
    offenders = []
    for path in sorted(BACKEND.rglob("*.py")):
        if any(part in {"node_modules", "__pycache__", ".venv"} for part in path.parts):
            continue
        with warnings.catch_warnings():
            warnings.simplefilter("error", SyntaxWarning)
            try:
                compile(path.read_text(encoding="utf-8"), str(path), "exec")
            except SyntaxError as error:  # a SyntaxWarning turned into an error
                offenders.append(f"{path.relative_to(BACKEND)}:{error.lineno}: {error.msg}")
    assert not offenders, "\n".join(offenders)
