"""C6-1: every value the server writes for a cluster run that the run page or the cluster-runs list turns into a locale
key (clusterRuns.outcome.*, resultName.*, decisionName.*, state.*, kind.*, step.*, eventResult.* - the timeline's result of
every event, C7-1) has that key in en and de (and es).

The values are enumerated from the code, not listed by hand: every call of finish() / stop() / event() in
backend/cluster_run*.py is read with ast, its value expression resolved (string constants, conditional expressions,
local assignments, a parameter's default and every caller's argument); the agent's own values (a step result, a
decision, a step name) from its constants in ClusterRunModel.cs. An expression this test cannot resolve fails it - a new
way of writing a value must be taught here, never skipped. Reads ../frontend and ../src (CI's checkout has both); only
where backend/ is not inside a checkout at all (a container with backend/ alone) it is skipped - a file missing from a
checkout fails it."""
import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
LOCALES = ROOT / "frontend" / "src" / "locales"
MODEL = ROOT / "src" / "OctofleetAgent.Service" / "Cluster" / "Run" / "ClusterRunModel.cs"
LANGUAGES = ("en", "de", "es")
# the event kinds whose result the run page shows as clusterRuns.resultName.* (cluster_run.detail_view's node results)
RESULT_KINDS = {"step_result", "confirm", "install", "outage"}


def agent_constants(cls: str, required: bool = True) -> set:
    text = MODEL.read_text(encoding="utf-8")
    match = re.search(r"public static class " + cls + r"\s*\{(.*?)\n\}", text, re.S)
    if match is None and not required:
        return set()   # StepResults: the agent's step results come with confirmed runs (a server that reads them has them)
    assert match, f"{cls} not found in {MODEL}"
    values = set(re.findall(r'=\s*"([a-z_]+)"', match.group(1)))
    assert values, cls
    return values


AGENT: dict = {}


def load_agent() -> None:
    AGENT.update({"result": agent_constants("StepResults", required=False), "decision": agent_constants("RunDecisions"),
                  "step": agent_constants("RunSteps")})


class Code:
    """The server's cluster run modules, parsed; resolves an expression to the string values it can have"""

    def __init__(self):
        self.files = sorted(BACKEND.glob("cluster_run*.py"))
        assert self.files, BACKEND
        self.trees = {f.name: ast.parse(f.read_text(encoding="utf-8")) for f in self.files}
        self.parents = {}
        self.functions = {}
        for name, tree in self.trees.items():
            for n in ast.walk(tree):
                for child in ast.iter_child_nodes(n):
                    self.parents[child] = (name, n)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.functions.setdefault(n.name, []).append(n)
        self.problems = []

    def calls(self, func: str):
        """Every call of func (plain or as a module attribute: cr.finish)"""
        for name, tree in self.trees.items():
            for n in ast.walk(tree):
                if isinstance(n, ast.Call):
                    f = n.func
                    if (isinstance(f, ast.Name) and f.id == func) or (isinstance(f, ast.Attribute) and f.attr == func):
                        yield name, n

    def enclosing(self, node):
        while node in self.parents:
            node = self.parents[node][1]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node
        return None

    @staticmethod
    def argument(call: ast.Call, index: int, keyword: str):
        for kw in call.keywords:
            if kw.arg == keyword:
                return kw.value
        return call.args[index] if len(call.args) > index else None

    def values(self, expr, where: str, seen=None) -> set:
        seen = seen or set()
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            return {expr.value}
        if isinstance(expr, ast.IfExp):
            return self.values(expr.body, where, seen) | self.values(expr.orelse, where, seen)
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "get" and expr.args \
                and isinstance(expr.args[0], ast.Constant) and AGENT.get(expr.args[0].value):
            return set(AGENT[expr.args[0].value])  # result.get("result"), step.get("decision"): the agent's own values
        if isinstance(expr, ast.Name):
            func = self.enclosing(expr)
            if func is None or (expr.id, id(func)) in seen:
                self.problems.append(f"{where}: {expr.id} not resolved")
                return set()
            seen = seen | {(expr.id, id(func))}
            found, assigned = set(), False
            for n in ast.walk(func):
                if isinstance(n, ast.Assign):
                    for target in n.targets:
                        if isinstance(target, ast.Name) and target.id == expr.id:
                            found |= self.values(n.value, where, seen)
                            assigned = True
                        elif isinstance(target, ast.Tuple) and isinstance(n.value, ast.Tuple):
                            for t, v in zip(target.elts, n.value.elts):
                                if isinstance(t, ast.Name) and t.id == expr.id:
                                    found |= self.values(v, where, seen)
                                    assigned = True
            params = [a.arg for a in func.args.args]
            kwonly = [a.arg for a in func.args.kwonlyargs]
            if expr.id in params or expr.id in kwonly:
                # a parameter: its default and what every caller passes
                if expr.id in kwonly:
                    default = func.args.kw_defaults[kwonly.index(expr.id)]
                    index = None
                else:
                    index = params.index(expr.id)
                    offset = len(params) - len(func.args.defaults)
                    default = func.args.defaults[index - offset] if index >= offset else None
                if default is not None:
                    found |= self.values(default, where, seen)
                for file, call in self.calls(func.name):
                    arg = self.argument(call, index if index is not None else 10 ** 6, expr.id)
                    if arg is not None:
                        found |= self.values(arg, f"{file}:{call.lineno}", seen)
                assigned = True
            if not assigned:
                self.problems.append(f"{where}: {expr.id} not resolved")
            return found
        self.problems.append(f"{where}: {ast.unparse(expr)} not resolved")
        return set()


def enumerate_values() -> tuple:
    code = Code()
    keys = {"outcome": set(), "resultName": set(), "decisionName": set(AGENT["decision"]), "kind": set(),
            "step": set(AGENT["step"]), "eventResult": set()}
    for file, call in code.calls("finish"):
        if len(call.args) >= 4 or any(k.arg == "outcome" for k in call.keywords):
            keys["outcome"] |= code.values(code.argument(call, 3, "outcome"), f"{file}:{call.lineno}")
    for file, call in code.calls("event"):
        kind = code.argument(call, 2, "kind")
        kinds = code.values(kind, f"{file}:{call.lineno}") if kind is not None else set()
        keys["kind"] |= kinds
        step = code.argument(call, 10 ** 6, "step")
        if isinstance(step, ast.Constant) and isinstance(step.value, str):
            keys["step"].add(step.value)   # "evaluate"; a step held in a variable is one of the steps collected below
        result = code.argument(call, 10 ** 6, "result")
        if result is not None:
            # C7-1: the timeline shows every event's result in the reader's language
            keys["eventResult"] |= code.values(result, f"{file}:{call.lineno}")
        if result is None or not (kinds & ({"report"} | RESULT_KINDS)):
            continue
        values = code.values(result, f"{file}:{call.lineno}")
        if "report" in kinds:
            keys["outcome"] |= values            # a node's report: clusterRuns.outcome.* on the run page
        if kinds & RESULT_KINDS:
            keys["resultName"] |= values
    # the decisions the server writes itself (apply_capacity: would_stop, not_reached)
    for tree in code.trees.values():
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign):
                for target, value in ((t, n.value) for t in n.targets):
                    pairs = zip(target.elts, value.elts) if isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple) \
                        else [(target, value)]
                    for t, v in pairs:
                        if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == "decision" \
                                and isinstance(v, ast.Constant):
                            keys["decisionName"].add(v.value)
    # every step name the server knows (module-level tuples named *STEPS*)
    for tree in code.trees.values():
        for n in tree.body:
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and "STEPS" in t.id for t in n.targets) \
                    and isinstance(n.value, (ast.Tuple, ast.List)):
                keys["step"] |= {e.value for e in n.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
    return keys, code.problems


def run_states() -> set:
    import cluster_run
    return set(cluster_run.STATES)


class LocaleKeysTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (ROOT / "frontend").is_dir() and not (ROOT / "src").is_dir():
            raise unittest.SkipTest(f"backend/ is not inside the repository checkout ({ROOT}): run with the repository mounted")
        load_agent()

    def test_every_value_the_server_writes_has_its_key(self):
        keys, problems = enumerate_values()
        self.assertEqual(problems, [], "values this test cannot enumerate - teach Code.values the new form")
        keys["state"] = run_states()
        # the run's outcomes must have been found at all (a refactor that hides them must not pass silently)
        self.assertTrue({"would_complete", "would_stop", "nothing_to_do", "failed", "stopped", "not_touched"} <= keys["outcome"],
                        keys["outcome"])
        missing = []
        for lang in LANGUAGES:
            runs = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))["clusterRuns"]
            for space, values in keys.items():
                for value in sorted(values):
                    if not isinstance(runs.get(space, {}).get(value), str) or not runs[space][value].strip():
                        missing.append(f"{lang}: clusterRuns.{space}.{value}")
        self.assertEqual(missing, [])

    def test_the_enumeration_finds_what_it_must(self):
        """The resolver itself: a parameter's default and its callers, a conditional, the agent's constants"""
        keys, _ = enumerate_values()
        self.assertIn("evaluate", keys["step"])
        self.assertIn("would_do", keys["decisionName"])
        self.assertIn("not_reached", keys["decisionName"])
        self.assertIn("report", keys["kind"])
        self.assertTrue({"handed_out", "would_stop", "failed", "timeout", "running"} <= keys["eventResult"], keys["eventResult"])
        if "class StepResults" in MODEL.read_text(encoding="utf-8"):
            self.assertTrue(AGENT["result"] >= {"done", "failed", "skipped", "refused", "cancelled"})


# A key written out in the frontend's code: t("a.b") / t('a.b') / t(`a.b`) without ${...}
LITERAL_KEY = re.compile(r"""\bt\(\s*(["'`])([A-Za-z][\w-]*(?:\.[\w-]+)+)\1""")


def literal_keys(text: str) -> list:
    return [key for _, key in LITERAL_KEY.findall(text)]


def locale_text(tree: dict, key: str):
    """The text of a key: a string, or a plural text ({one, other}) - None when there is none"""
    for part in key.split("."):
        if not isinstance(tree, dict) or part not in tree:
            return None
        tree = tree[part]
    if isinstance(tree, str) or (isinstance(tree, dict) and isinstance(tree.get("other"), str)):
        return tree
    return None


class FrontendLiteralKeysTests(unittest.TestCase):
    """dep240: every key the frontend names literally in t(...) exists in en, de and es. Round 7 put clusterRuns.copy.done
    and .stopped (Copy as text) under nodeDetail.copy - the copied text showed the raw key in every language, and no
    check saw it (check:i18n counts hard-coded text, the tests above the server's values)."""

    @classmethod
    def setUpClass(cls):
        if not (ROOT / "frontend").is_dir():
            raise unittest.SkipTest(f"backend/ is not inside the repository checkout ({ROOT}): run with the repository mounted")

    # Not this stack's: the discovery page names these on origin/main without a locale text (it shows the raw key); the
    # discovery branch adds them (3df1efc52), the deploy branch has them. Adding them here too would give the deploy merge
    # the same keys twice in one JSON block - so they are named, nothing else is let through.
    ELSEWHERE = {"discovery.enable", "discovery.disable"}

    def test_every_literal_key_exists_in_every_language(self):
        locales = {lang: json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8")) for lang in LANGUAGES}
        files = [f for f in sorted((ROOT / "frontend" / "src").rglob("*.ts*")) if "locales" not in f.parts]
        found, missing = 0, []
        for f in files:
            for key in literal_keys(f.read_text(encoding="utf-8")):
                found += 1
                if key in self.ELSEWHERE:
                    continue
                missing += [f"{lang}: {key} ({f.relative_to(ROOT)})" for lang in LANGUAGES if locale_text(locales[lang], key) is None]
        self.assertGreater(found, 1000, "the frontend's t(...) calls were not found")
        self.assertEqual(missing, [])

    def test_the_finder_and_the_lookup(self):
        self.assertEqual(literal_keys('t("clusterRuns.copy.done") t(\'a.b\', { n }) t(`x.y`) t(`x.${k}`) t("plain") tx("q.r")'),
                         ["clusterRuns.copy.done", "a.b", "x.y"])
        tree = {"a": {"b": "B", "n": {"one": "1", "other": "n"}, "o": {"x": "y"}}}
        self.assertEqual(locale_text(tree, "a.b"), "B")
        self.assertEqual(locale_text(tree, "a.n"), {"one": "1", "other": "n"})
        self.assertIsNone(locale_text(tree, "a.o"))      # a group of keys is no text
        self.assertIsNone(locale_text(tree, "a.c"))


if __name__ == "__main__":
    unittest.main()
