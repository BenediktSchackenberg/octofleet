"""MAC vendors (IEEE OUI): lookup from the bundled snapshot, MA-M/MA-S before MA-L, locally administered MACs
(randomised, virtual) without a vendor, the IEEE CSV format, a sync that replaces the copy and a failed sync that
says why and keeps what was there; the server's own neighbor table for probe hits."""
import asyncio
import json

import httpx
import pytest

import discovery_evidence
import oui

HEADER = "Registry,Assignment,Organization Name,Organization Address\n"


@pytest.fixture(autouse=True)
def snapshot():
    oui._cache.update(prefixes=oui.read_snapshot(), source="snapshot")
    yield
    oui._cache.update(prefixes=None, source=None)


def test_snapshot_lookup_and_locally_administered_macs():
    assert oui.lookup("00:50:56:aa:bb:cc") == {"vendor": "VMware, Inc.", "registry": "MA-L", "prefix": "005056"}
    assert oui.lookup("00-15-5D-01-02-03")["vendor"] == "Microsoft Corporation"
    assert oui.lookup("ac1f6b000001")["vendor"] == "Super Micro Computer, Inc."
    # KVM/QEMU's 52:54:00 and every randomised Wi-Fi MAC are locally administered: no vendor, marked as such
    assert oui.lookup("52:54:00:12:34:56") == {"local": True}
    assert oui.lookup("da:a1:19:00:00:01") == {"local": True}
    assert oui.lookup("not a mac") is None and oui.lookup(None) is None
    assert len(oui._cache["prefixes"]) > 30000


def test_longer_assignments_win():
    oui._cache["prefixes"].update({"0050C2ABC": ("Small Vendor (MA-S)", "MA-S"), "0050C2A": ("Medium Vendor (MA-M)", "MA-M")})
    assert oui.lookup("00:50:c2:ab:c1:23")["vendor"] == "Small Vendor (MA-S)"
    assert oui.lookup("00:50:c2:a0:00:01")["vendor"] == "Medium Vendor (MA-M)"


def test_ieee_csv():
    rows = oui.parse_csv(HEADER + 'MA-L,AC1F6B,"Super Micro Computer, Inc.","980 Rock Ave San Jose CA US 95131"\n'
                         'MA-L,XYZ,Broken,\nMA-L,0050C2A,Too long for MA-L,\n', "MA-L")
    assert rows == [("AC1F6B", "Super Micro Computer, Inc.", "MA-L")]
    assert oui.parse_csv(HEADER + "MA-M,0050C2A,Medium Vendor,addr\n", "MA-M") == [("0050C2A", "Medium Vendor", "MA-M")]
    with pytest.raises(ValueError, match="not an IEEE listing"):
        oui.parse_csv("<html>Access denied</html>", "MA-L")


class Pool:
    def __init__(self):
        self.copied, self.status, self.deleted, self.marked = [], [], 0, 0

    def acquire(self):
        pool = self

        class Conn:
            async def execute(self, sql, *args):
                if sql.startswith("DELETE FROM oui_vendors"):
                    pool.deleted += 1
                elif "class_version = NULL" in sql:
                    pool.marked += 1  # the vendors changed: every row is classified again
                elif "discovery_method_status" in sql:
                    pool.status.append((args[0], json.loads(args[2]), args[3]))

            async def copy_records_to_table(self, table, records, columns):
                pool.copied = list(records)

            async def fetchval(self, sql, *args):
                return False  # no PXE registry here

            async def fetch(self, sql, *args):
                return [{"prefix": p, "vendor": v, "registry": r} for p, v, r in pool.copied]

            def transaction(self):
                class Tx:
                    async def __aenter__(self):
                        return self

                    async def __aexit__(self, *exc):
                        return False
                return Tx()

        class Ctx:
            async def __aenter__(self):
                return Conn()

            async def __aexit__(self, *exc):
                return False
        return Ctx()


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_a_sync_replaces_the_copy_and_records_the_counts(monkeypatch):
    monkeypatch.setattr(oui, "MIN_ROWS", 1)
    answers = {"/oui/oui.csv": HEADER + "MA-L,AC1F6B,Super Micro Computer Inc.,x\nMA-L,005056,VMware Inc.,x\n",
               "/oui28/mam.csv": HEADER + "MA-M,0050C2A,Medium Vendor,x\n",
               "/oui36/oui36.csv": HEADER + "MA-S,0050C2ABC,Small Vendor,x\n"}
    pool = Pool()
    result = asyncio.run(oui.sync(pool, client(lambda request: httpx.Response(200, text=answers[request.url.path])), gap=0))
    assert result == {"MA-L": 2, "MA-M": 1, "MA-S": 1}
    assert pool.deleted == 1 and len(pool.copied) == 4 and pool.marked == 1
    assert pool.status == [("oui_sync", {"MA-L": 2, "MA-M": 1, "MA-S": 1}, None)]
    assert oui._cache["source"] == "synced" and oui.lookup("ac1f6b000001")["vendor"] == "Super Micro Computer Inc."


def test_a_failed_sync_says_why_and_keeps_the_data():
    pool = Pool()
    result = asyncio.run(oui.sync(pool, client(lambda request: httpx.Response(503, text="busy")), gap=0))
    assert result == {"error": "MA-L: HTTP 503 from https://standards-oui.ieee.org"}
    assert pool.deleted == 0 and pool.status == [("oui_sync", {}, "MA-L: HTTP 503 from https://standards-oui.ieee.org")]
    assert oui._cache["source"] == "snapshot" and oui.lookup("005056000001")["vendor"] == "VMware, Inc."

    def unreachable(request):
        raise httpx.ConnectError("no route")
    pool = Pool()
    assert asyncio.run(oui.sync(pool, client(unreachable), gap=0)) == {
        "error": "cannot reach https://standards-oui.ieee.org: ConnectError"}
    # a listing that is too short (an error page, a truncated download) does not replace the copy
    pool = Pool()
    short = asyncio.run(oui.sync(pool, client(lambda request: httpx.Response(200, text=HEADER)), gap=0))
    assert short["error"].startswith("MA-L listing has only 0 rows") and pool.deleted == 0


def test_setting_defaults_to_on():
    assert oui.parse_setting(None) is True
    assert oui.parse_setting('{"enabled": false}') is False
    assert oui.parse_setting({"enabled": "no"}) is True


def test_server_neighbor_table(tmp_path):
    table = tmp_path / "arp"
    table.write_text(
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "10.0.0.21        0x1         0x2         ac:1f:6b:00:00:01     *        eth0\n"
        "10.0.0.22        0x1         0x0         00:00:00:00:00:00     *        eth0\n"
        "10.0.0.23        0x1         0x6         00:50:56:00:00:02     *        eth0\n")
    assert discovery_evidence.arp_table(str(table)) == {"10.0.0.21": "ac:1f:6b:00:00:01", "10.0.0.23": "00:50:56:00:00:02"}
    assert discovery_evidence.arp_table(str(tmp_path / "missing")) == {}
