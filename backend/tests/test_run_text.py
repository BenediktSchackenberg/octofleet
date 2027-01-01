"""C7-1: a cluster run's texts as codes (run_text.py, the agent's RunText.cs, frontend/src/lib/run-text.ts).

Enumerated from the code, never listed by hand: every Tx.Of / Tx.Plural of the agent (its code and template must be
literals - a code made at run time could have no locale key), every template the server registers (run_text.CATALOG of
the cluster run modules). A code the agent and the server both use has one template. The locales' "runText": en is
exactly these templates, de and es have every code with the same placeholders and the same plural forms. And the
server's own texts render back to their English (the UI's rule: else the English is shown).

Reads ../src and ../frontend (CI's checkout has both); only where backend/ is not inside a checkout it is skipped."""
import importlib
import json
import re
import unittest
from datetime import datetime, timezone
from pathlib import Path

import run_text

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "src" / "OctofleetAgent.Service"
LOCALES = ROOT / "frontend" / "src" / "locales"
BACKEND = Path(__file__).resolve().parents[1]  # backend/ itself: also when it is mounted alone (the quick check)
STR = r'"((?:[^"\\]|\\.)*)"'
PLACEHOLDER = re.compile(r"\{([A-Za-z][A-Za-z0-9]*)\}")


def unescape(text: str) -> str:
    return re.sub(r"\\(.)", lambda m: m.group(1), text)


def agent_codes() -> tuple:
    """code -> {template | (one, other)} from the agent's sources; and the calls that are not literal"""
    codes, problems = {}, []
    for path in sorted(AGENT.rglob("*.cs")):
        text = path.read_text(encoding="utf-8")
        if path.name == "RunText.cs":
            continue
        calls = len(re.findall(r"\bTx\.(?:Of|Plural)\(", text))
        found = 0
        for m in re.finditer(r"\bTx\.Of\(\s*" + STR + r"\s*,\s*" + STR, text):
            codes.setdefault(m.group(1), set()).add(unescape(m.group(2)))
            found += 1
        for m in re.finditer(r"\bTx\.Plural\(\s*" + STR + r"\s*,[^,]+,\s*" + STR + r"\s*,\s*" + STR, text):
            codes.setdefault(m.group(1), set()).add((unescape(m.group(2)), unescape(m.group(3))))
            found += 1
        if found != calls:
            problems.append(f"{path.name}: {calls - found} Tx.Of/Tx.Plural call(s) without a literal code and template")
    return codes, problems


def server_codes() -> dict:
    for path in sorted(BACKEND.glob("cluster_run*.py")) + sorted(BACKEND.glob("cluster_window.py")):
        importlib.import_module(path.stem)
    return dict(run_text.CATALOG)


def as_locale(template):
    return template if isinstance(template, str) else {"one": template[0], "other": template[1]}


def placeholders(template) -> list:
    texts = [template] if isinstance(template, str) else [template["one"], template["other"]]
    return [sorted(set(PLACEHOLDER.findall(t))) for t in texts]


def all_codes() -> tuple:
    agent, problems = agent_codes()
    merged = {}
    for code, templates in agent.items():
        if len(templates) != 1:
            problems.append(f"agent {code}: {len(templates)} different templates")
        merged[code] = as_locale(next(iter(templates)))
    for code, template in server_codes().items():
        if code in merged and merged[code] != as_locale(template):
            problems.append(f"{code}: the agent says {merged[code]!r}, the server {as_locale(template)!r}")
        merged[code] = as_locale(template)
    return merged, problems


def coded_items(value, path="$"):
    """Every (path, english, node) of a stored item's "t": its fields, its details line by line"""
    if isinstance(value, dict):
        t = value.get("t")
        if isinstance(t, dict):
            for field, node in t.items():
                if node is None:
                    continue
                if field == "details" and isinstance(node, list):
                    for i, n in enumerate(node):
                        yield f"{path}.details[{i}]", (value.get("details") or [None] * (i + 1))[i], n
                else:
                    yield f"{path}.{field}", value.get(field), node
        for k, v in value.items():
            if k != "t":
                yield from coded_items(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from coded_items(v, f"{path}[{i}]")


def not_rendering_back(value) -> list:
    out = []
    for path, en, node in coded_items(value):
        if not run_text.renders_back(en if isinstance(en, str) else None, node):
            out.append(f"{path}: {en!r}")
    return out


class CodesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not AGENT.is_dir() or not LOCALES.is_dir():
            raise unittest.SkipTest(f"backend/ is not inside the repository checkout ({ROOT}): run with the repository mounted")
        cls.codes, cls.problems = all_codes()

    def test_every_code_is_a_literal_with_one_template(self):
        self.assertEqual(self.problems, [])
        self.assertGreater(len(self.codes), 300)

    def test_no_code_takes_the_step_names_prefix(self):
        """step.<id> is a step's name (run_text.step, Tx.Step): every renderer shows the step's own name for it - a text
        coded step.<something> would never render (the reader would get the English)"""
        self.assertEqual(sorted(c for c in self.codes if c.startswith("step.")), [])

    def test_c8_2_sizes_are_numbers_the_page_formats(self):
        """num.gb: no template - the page writes the number in the reader's format; English as the server wrote it"""
        self.assertEqual(sorted(c for c in self.codes if c.startswith("num.")), [])
        for mb, text in ((72 * 1024, "72.0 GB"), (1536, "1.5 GB"), (2048 * 1024, "2,048.0 GB")):
            value = run_text.gb(mb)
            self.assertEqual((value.en, value.node["a"]["value"]), (text, text.replace(" GB", "").replace(",", "")))
            self.assertTrue(run_text.renders_back(value.en, value.node))
        page = (ROOT / "frontend/src/lib/run-text.ts").read_text(encoding="utf-8")
        self.assertIn('node.c === "num.gb"', page)
        self.assertIn('de: "de-DE"', page)

    def test_en_is_exactly_the_codes_templates(self):
        en = json.loads((LOCALES / "en.json").read_text(encoding="utf-8"))["runText"]
        self.assertEqual(sorted(set(self.codes) - set(en)), [], "codes without a locale text")
        self.assertEqual(sorted(set(en) - set(self.codes)), [], "locale texts no code uses")
        self.assertEqual({k: v for k, v in en.items() if self.codes.get(k) != v}, {}, "en differs from the code's template")

    def test_de_and_es_have_every_code_with_the_same_placeholders(self):
        for lang in ("de", "es"):
            texts = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))["runText"]
            problems = []
            for code, template in self.codes.items():
                text = texts.get(code)
                if text is None:
                    problems.append(f"missing {code}")
                elif isinstance(text, dict) != isinstance(template, dict):
                    problems.append(f"{code}: plural forms differ")
                elif placeholders(text) != placeholders(template):
                    problems.append(f"{code}: placeholders {placeholders(text)} != {placeholders(template)}")
                elif any(not t.strip() for t in ([text] if isinstance(text, str) else text.values())):
                    problems.append(f"{code}: empty")
            self.assertEqual(problems, [], lang)
            self.assertEqual(sorted(set(texts) - set(self.codes)), [], lang)

    def test_codes_made_at_run_time_are_registered(self):
        """The server's codes built from a value (a role kind, a mode): every value they can have has its template"""
        import cluster_run
        for key in cluster_run.ROLE_KINDS:
            label, how = cluster_run.role_kind_tx(key)
            self.assertEqual(label.en, cluster_run.ROLE_KINDS[key][0], key)
            self.assertEqual(how.en, cluster_run.ROLE_KINDS[key][2], key)
        for mode in cluster_run.MODES:
            self.assertIn(f"mode.{mode}", run_text.CATALOG)
        sources = "\n".join(p.read_text(encoding="utf-8") for p in sorted(BACKEND.glob("cluster_*.py")))
        dynamic = sorted(set(re.findall(r'\btx\(f"([^"]+)"', sources)))
        # why a staged run does not start on all nodes: every reason the check gives has its template
        import cluster_run_stage
        refusals = set(re.findall(r'"code": "(staged_[a-z_]+)"', (BACKEND / "cluster_run_steps.py").read_text(encoding="utf-8")))
        self.assertGreaterEqual(len(refusals), 5)
        for code in refusals:
            self.assertIn(f"stage.refusal.{code}", run_text.CATALOG)
        # why no further node installs: the same, with the values the text names
        self.assertEqual(set(cluster_run_stage.WATCH_VALUES), set(cluster_run_stage.WATCHED))
        for code, values in cluster_run_stage.WATCH_VALUES.items():
            self.assertEqual(set(re.findall(r"{(\w+)}", run_text.CATALOG[f"stage.watch.{code}"])), set(values), code)
        self.assertEqual(dynamic, ["kind.how.{key}", "kind.{key}", "mode.{mode}", "stage.refusal.{r['code']}",
                                   "stage.watch.{problem['c']}"], "a new code made at run time: test it here")

    def test_every_literal_code_the_server_uses_is_registered(self):
        """tx() raises on a code with no template: in a stop or a finish that would leave a run in its state - so every
        literal code of the cluster run modules must be in the catalog (found by reading the sources, not by running)"""
        server_codes()
        used = set()
        for path in sorted(BACKEND.glob("cluster_*.py")):
            used |= set(re.findall(r'\btx\(\s*"([^"]+)"', path.read_text(encoding="utf-8")))
        self.assertGreater(len(used), 100)
        self.assertEqual(sorted(used - set(run_text.CATALOG)), [])

    def test_no_plain_english_reaches_a_run_text_sink(self):
        """The run's reason (finish, stop), its events' message, a skipped step's reason: a code, never a bare string -
        a literal or f-string there would be shown in English to a German or Spanish reader"""
        found = []
        for name in ("cluster_run.py", "cluster_run_steps.py", "cluster_run_auto.py"):
            found += [f"{name}:{n}: {text}" for n, text in plain_sinks((BACKEND / name).read_text(encoding="utf-8"))]
        self.assertEqual(found, [])

    def test_the_sink_guard_skips_only_the_alerts(self):
        """The alerts' English (mail, webhook) is skipped for the call it is in - not a line more"""
        source = ('await cluster_run_auto.queue_alert(conn, run, "x", node=n,\n'
                  '                                   message=f"Cluster run of {c} (at most {m} min)")\n'
                  'await cr.event(conn, run_id, "x", message=f"plain {english}")\n'
                  'await stop(conn, run, "plain", detail={})\n')
        self.assertEqual([n for n, _ in plain_sinks(source)], [3, 4])


SINK = re.compile(r'(?:\bmessage=|\bawait (?:cr\.)?finish\(conn, [^,]+, "[a-z]+", "[a-z_]+", |'
                  r'\bawait stop\(conn, [^,]+, |\bawait (?:skip_node|record_skip|untouched_node)\(conn, run, node, |'
                  r'\bawait wait_click\(conn, run, node, )(f?"[^"]*")')


def plain_sinks(source: str) -> list:
    """(line, text) of each literal or f-string at a run text sink; a queue_alert(...) call's lines are the alert
    system's (its English goes to mail and webhooks, not to a run page)"""
    found, depth = [], 0
    for n, line in enumerate(source.splitlines(), 1):
        if depth <= 0 and "queue_alert(" in line:
            depth, rest = 0, line[line.index("queue_alert("):]
        else:
            rest = line if depth > 0 else ""
        if rest:
            depth += rest.count("(") - rest.count(")")
            continue
        found += [(n, m.group(1)[:80]) for m in SINK.finditer(line)]
    return found


class PluralTests(unittest.TestCase):
    """C7-2: real singular and plural forms - never "line(s)", "VM(s)" - in the code's templates, the locales and the
    server's own English"""
    MARKER = re.compile(r"[A-Za-z]\((s|es|e|n|en|er)\)")

    def test_no_template_or_locale_text_says_s_in_brackets(self):
        if not LOCALES.is_dir():
            self.skipTest("run with the repository mounted")
        found = []
        codes, _ = all_codes()
        for code, template in codes.items():
            for text in ([template] if isinstance(template, str) else template.values()):
                if self.MARKER.search(text):
                    found.append(f"code {code}: {text}")
        for lang in ("en", "de", "es"):
            data = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
            stack = [("clusterRuns", data["clusterRuns"]), ("runText", data["runText"])]
            while stack:
                path, value = stack.pop()
                if isinstance(value, dict):
                    stack += [(f"{path}.{k}", v) for k, v in value.items()]
                elif isinstance(value, str) and self.MARKER.search(value):
                    found.append(f"{lang} {path}: {value}")
        self.assertEqual(found, [])

    def test_no_string_in_the_cluster_run_code_says_s_in_brackets(self):
        """The server's own English (a reason, an audit outcome, a log line) and the agent's: real plurals there too (a
        comment and a .replace() of what older agents wrote are no text of ours)"""
        literal = re.compile(r'"[^"\n]*[A-Za-z]\((?:s|es)\)[^"\n]*"')
        sources = sorted(BACKEND.glob("cluster_*.py")) + sorted(BACKEND.glob("routers/cluster_*.py"))
        self.assertGreater(len(sources), 5)
        # the agent's code: in every checkout (CI); absent only where backend/ is mounted alone (the quick check)
        if AGENT.is_dir() or LOCALES.is_dir():
            agent = sorted((AGENT / "Cluster").rglob("*.cs"))
            self.assertGreater(len(agent), 5)
            sources += agent
        found = [f"{p.name}:{n}: {m.group(0)[:80]}" for p in sources
                 for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
                 if not line.lstrip().startswith(("#", "//", "///")) and ".replace(" not in line for m in literal.finditer(line)]
        self.assertEqual(found, [])

    def test_plural_forms_by_count(self):
        for count, text in ((0, "0 running VMs"), (1, "1 running VM"), (2, "2 running VMs")):
            got = run_text.tx("plan.vms", count=count, memory="", others=run_text.tx("plan.others_none"))
            self.assertTrue(got.startswith(text + " "), got)
            self.assertEqual(run_text.render(got.node), got)


class RendersBackTests(unittest.TestCase):
    """The server's own texts and the items it changes: each code gives exactly the English kept next to it"""

    def test_the_renderer(self):
        node = run_text.tx("plan.vms", count=2, memory=" (8.0 GB)", others=run_text.tx("plan.others_none")).node
        self.assertEqual(run_text.render(node), "2 running VMs (8.0 GB) and no other role to move")
        one = run_text.tx("plan.vms", count=1, memory="", others=run_text.tx("plan.others_none"))
        self.assertEqual(one, "1 running VM and no other role to move")
        self.assertEqual(run_text.render(one.node), one)
        self.assertTrue(run_text.renders_back(one, one.node))
        self.assertFalse(run_text.renders_back("something else", one.node))
        self.assertFalse(run_text.renders_back("x", {"c": "no.such.code", "a": {}}))
        # one pass: a value that looks like a placeholder is never filled again
        odd = run_text.tx("cap.node", node="{text}", text="x")
        self.assertEqual(odd, "{text}: x")
        self.assertEqual(run_text.render(odd.node), "{text}: x")
        # a string operation gives a plain string: its code is gone, never a stale one
        self.assertIsNone(getattr(one.replace("VM", "vm"), "node", None))
        joined = run_text.join("; ", ["a", one])
        self.assertEqual(run_text.render(joined.node), "a; 1 running VM and no other role to move")

    def test_the_plan_the_capacity_and_the_drain(self):
        import cluster_run
        for parts, locals_ in fixtures():
            order = cluster_run.plan_order(parts, {cluster_run.short(m["hostname"]): m.get("local") for m in locals_})
            self.assertEqual(not_rendering_back(order), [])
            self.assertTrue(all(n.get("t", {}).get("reason") for n in order), order)
            fits = cluster_run.capacity(parts, locals_, NOW)
            self.assertEqual(not_rendering_back(fits), [])
            for fit in fits:
                report = {"steps": [{"step": "precheck", "decision": "would_do", "action": "a", "reason": "r"},
                                    {"step": "drain", "decision": "would_do", "action": "a", "reason": "r", "checks": []},
                                    {"step": "install", "decision": "would_do", "action": "a", "reason": "r"}]}
                cluster_run.apply_capacity(report, fit, {"vms": [], "roles": []}, fit["node"], parts["roles"]["items"])
                self.assertEqual(not_rendering_back(report), [], fit["value"])
            self.assertEqual(not_rendering_back(cluster_run.role_types(parts)), [])
            self.assertEqual(not_rendering_back(cluster_run.role_fates(parts, locals_)), [])

    def test_a_stale_code_is_dropped_when_the_text_changes(self):
        import cluster_run
        step = {"action": "x", "t": {"action": run_text.tx("plan.not_touched_step").node}}
        cluster_run.set_text(step, "action", "a plain text")
        self.assertNotIn("t", step)
        cluster_run.set_text(step, "reason", run_text.tx("plan.not_reached", step=run_text.step("drain")))
        self.assertEqual(step["reason"], "not reached: the run would stop at drain")
        self.assertEqual(not_rendering_back(step), [])


NOW = datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc)
GB = 1024


def _part(items):
    return {"ok": True, "items": items}


def _role(name, owner, preferred=None, type_=111, core=False, resources=None):
    return {"name": name, "ownerNode": owner, "preferredOwners": preferred, "type": type_, "isCore": core,
            "resources": resources or [], "state": 0}


def _member(name, free_gb, vms=(), hyper_v=True, at=NOW):
    return {"hostname": f"{name}.example.test", "local": {
        "readAt": at.isoformat(), "freeMb": free_gb * GB, "totalMb": 64 * GB, "hyperV": hyper_v,
        "vms": [{"name": v, "running": True, "neededMb": mb * GB, "stopActionName": stop} for v, mb, stop in vms]}}


def fixtures() -> list:
    """S2D with VMs (fits, does not fit, memory unknown, a VM without a role, a SQL availability group, a role of an
    unknown type), and a file server cluster without Hyper-V"""
    nodes = _part([{"name": n, "state": 0, "stateName": "Up"} for n in ("S2N1", "S2N2", "S2N3")])
    roles = _part([_role("Cluster Group", "S2N1", None, 1, True), _role("VM1", "S2N2", ["S2N2", "S2N3"]),
                   _role("VM2", "S2N2", ["S2N1", "S2N2"]), _role("BIG", "S2N3", ["S2N3"]),
                   _role("AG1", "S2N1", ["S2N1", "S2N2"], 9999, resources=[{"type": "SQL Server Availability Group"}]),
                   _role("ODD", "S2N3", None, 4242), _role("FS1", "S2N1", ["S2N2"], 100)])
    s2d = {"nodes": nodes, "roles": roles}
    members = [_member("S2N1", 20), _member("S2N2", 10, [("VM1", 4, "save"), ("VM2", 4, "turn off"), ("LOCAL", 2, "shut down")]),
               _member("S2N3", 6, [("BIG", 40, "save")])]
    unknown = [_member("S2N1", 20), {"hostname": "S2N2.example.test", "local": None}, _member("S2N3", 6, [("BIG", 40, "save")])]
    stale = [_member("S2N1", 20, at=datetime(2026, 12, 1, tzinfo=timezone.utc)), _member("S2N2", 10), _member("S2N3", 6)]
    fs = {"nodes": _part([{"name": "FSN1", "state": 0, "stateName": "Up"}, {"name": "FSN2", "state": 0, "stateName": "Up"}]),
          "roles": _part([_role("Cluster Group", "FSN1", None, 1, True), _role("FS-DATA", "FSN1", ["FSN2"], 100),
                          _role("FS-LOGS", "FSN2", ["FSN2"], 100), _role("DTC", "FSN2", None, 103)])}
    fs_members = [_member("FSN1", 8, hyper_v=False), _member("FSN2", 8, hyper_v=False)]
    return [(s2d, members), (s2d, unknown), (s2d, stale), (fs, fs_members)]


if __name__ == "__main__":
    unittest.main()
