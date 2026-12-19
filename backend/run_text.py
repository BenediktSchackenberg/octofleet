"""C7-1: the server's run texts as codes with parameters - the mirror of the agent's RunText.cs.

A text is kept as it always was (its English: the fallback for old runs, the log, the audit, the diagnostics) and, next
to it, as a node the UI renders in its language (frontend/src/lib/run-text.ts with frontend/src/locales/*.json
"runText"): a string (a name or a value, shown as it is), {"c": code, "a": {name: node}} or {"j": separator, "i": [node]}.
A plural text's template is (one, other), chosen by its parameter "count". The UI shows a translation only when its
English template with the parameters gives exactly the stored English - a code that does not match is never shown.

Every module registers its templates (register()); a test compares them with the agent's and with the locales."""
import re
from typing import Iterable, Optional, Union

Template = Union[str, tuple]
CATALOG: dict = {}
_PLACEHOLDER = re.compile(r"\{([A-Za-z][A-Za-z0-9]*)\}")


def register(texts: dict) -> dict:
    """Adds a module's templates (code -> template, or (one, other) for a plural text); a code is defined once"""
    for code, template in texts.items():
        if code in CATALOG and CATALOG[code] != template:
            raise ValueError(f"run text {code} defined twice with different templates")
        CATALOG[code] = template
    return texts


class Tx(str):
    """A run text: a string - its English, so it goes wherever a string goes (the log, the audit, json.dumps) - with its
    node (None: a name or a value, shown as it is). A string operation on it gives a plain string: the code is gone."""

    def __new__(cls, en: str, node=None):
        obj = super().__new__(cls, en)
        obj.node = node
        return obj

    @property
    def en(self) -> str:
        return str(self)

    def __repr__(self) -> str:
        return f"Tx({str(self)!r})"

    def __add__(self, other) -> "Tx":
        return join("", [self, other])

    def __radd__(self, other) -> "Tx":
        return join("", [other, self])

    __hash__ = str.__hash__


def as_tx(value) -> Tx:
    """A parameter as a text: a Tx as it is, None as "-", anything else as its string (a value)"""
    if isinstance(value, Tx):
        return value
    if value is None:
        return Tx("-")
    if isinstance(value, bool):
        return Tx(str(value).lower())
    return Tx(str(value))


def node_of(value) -> object:
    t = as_tx(value)
    return t.node if t.node is not None else t.en


def tx(code: str, /, **args) -> Tx:
    """The text of a registered code with its parameters (a plural text by args["count"])"""
    template = CATALOG.get(code)
    if template is None:
        raise KeyError(f"run text {code} is not registered")
    if isinstance(template, tuple):
        template = template[0] if args.get("count") == 1 else template[1]
    values = {name: as_tx(v) for name, v in args.items()}

    def fill(m):
        name = m.group(1)
        if name not in values:
            raise KeyError(f"run text {code}: no value for {{{name}}}")
        return values[name].en

    return Tx(_PLACEHOLDER.sub(fill, template), {"c": code, "a": {k: node_of(v) for k, v in values.items()}})


def step(step_id: str) -> Tx:
    """A step's name as a parameter (code step.<id>: the UI shows the step's own name)"""
    return Tx(step_id, {"c": f"step.{step_id}", "a": {}})


def join(separator: str, items: Iterable) -> Tx:
    """Texts joined; all of them names or values: one value"""
    parts = [as_tx(i) for i in items]
    en = separator.join(p.en for p in parts)
    if all(p.node is None for p in parts):
        return Tx(en)
    return Tx(en, {"j": separator, "i": [p.node if p.node is not None else p.en for p in parts]})


def stored(en: Optional[str], node) -> Tx:
    """A text as it was stored: its English and its node"""
    return Tx(en or "", node)


def texts(**fields) -> Optional[dict]:
    """The "t" object of a stored item: the coded texts by field; None when none is coded"""
    out = {k: v.node for k, v in fields.items() if isinstance(v, Tx) and v.node is not None}
    return out or None


def en(value) -> Optional[str]:
    """The English of a text (None stays None)"""
    return None if value is None else as_tx(value).en


def gb(mb) -> Tx:
    """C8-2: MB as GB with one decimal - "72.0 GB" in English ("1,024.0 GB"), coded num.gb with the plain number so the
    UI writes it in the reader's number format ("72,0 GB"); every renderer knows num.gb (no template)"""
    return Tx(f"{mb / 1024:,.1f} GB", {"c": "num.gb", "a": {"value": f"{mb / 1024:.1f}"}})


def render(node, templates: Optional[dict] = None) -> str:
    """A node rendered with the English templates (the UI's renderer, for tests and checks)"""
    templates = CATALOG if templates is None else templates
    if isinstance(node, str):
        return node
    if "j" in node:
        return node["j"].join(render(i, templates) for i in node["i"])
    args = node.get("a") or {}
    if node["c"] == "num.gb":
        return f"{float(args['value']):,.1f} GB"
    template = templates[node["c"]] if not node["c"].startswith("step.") else node["c"][len("step."):]
    if isinstance(template, tuple):
        template = template[0] if args.get("count") == "1" else template[1]
    return _PLACEHOLDER.sub(lambda m: render(args[m.group(1)], templates), template)


def renders_back(en_text: Optional[str], node) -> bool:
    """The UI's rule: the node gives exactly the English (else the English is shown)"""
    if node is None:
        return True
    try:
        return render(node) == (en_text or "")
    except (KeyError, TypeError, AttributeError):
        return False
