"""OS end of life: which product and release a row runs (classification, AD name and build), its state against the
data and the admin overrides, the snapshot, and a sync that fails readably and keeps the old copy."""
import asyncio
import json
from datetime import date

import httpx
import pytest

import os_eol

TODAY = date(2026, 12, 16)


@pytest.fixture(autouse=True)
def snapshot():
    os_eol._cache.update(releases=os_eol.read_snapshot(), source="snapshot", overrides={})
    yield
    os_eol._cache.update(releases=None, source=None, overrides={})


def banner_row(product, release):
    return {"classification": {"os": {"name": "x", "product": product, "release": release}}}


def test_the_snapshot_has_every_product():
    assert set(os_eol._cache["releases"]) == set(os_eol.PRODUCTS)
    assert os_eol._cache["releases"]["ubuntu"]["16.04"][1] == date(2021, 4, 2)


@pytest.mark.parametrize("row, state, release, eol", [
    (banner_row("ubuntu", "16.04"), "unsupported", "16.04", "2021-04-02"),  # standard and ESM over
    (banner_row("ubuntu", "24.04"), "supported", "24.04", "2029-05-31"),
    (banner_row("debian", "11"), "extended", "11", "2026-08-31"),  # LTS over, ELTS until 2031
    (banner_row("debian", "13"), "supported", "13", "2030-06-30"),
    ({"os_name": "Windows Server 2012 R2 Standard"}, "unsupported", "2012-r2", "2023-10-10"),
    ({"os_name": "Windows Server 2019 Datacenter"}, "supported", "2019", "2029-01-09"),
    ({"os_name": "Windows 10 Enterprise", "details": {"osVersion": "10.0 (19045)"}}, None, "10-22h2", None),
    ({"os_name": "Windows 10 Enterprise LTSC", "details": {"osVersion": "10.0 (17763)"}}, None, "10-1809-e-lts", None),
    ({"os_name": "Windows 11 Pro", "details": {"osVersion": "10.0 (22631)"}}, None, "11-23h2-w", None),
    ({"os_name": "Windows 7 Professional"}, "unsupported", "7-sp1", None),
    ({"os_name": "Red Hat Enterprise Linux Server 7.9"}, "extended", "7", "2024-06-30"),
    ({"os_name": "SUSE Linux Enterprise Server 15 SP5"}, None, "15.5", None),
])
def test_product_release_and_state(row, state, release, eol):
    result = os_eol.status_of(row, TODAY)
    assert result["release"] == release
    if state:
        assert result["state"] == state
    if eol:
        assert result["eolFrom"] == eol
    assert result["label"]


def test_the_ad_name_gives_the_release_when_the_rule_names_only_the_product():
    row = {"os_name": "Windows Server 2012 R2 Standard", "details": {"osVersion": "6.3 (9600)"},
           "classification": {"os": {"name": "Windows Server", "product": "windows-server", "release": None}}}
    result = os_eol.status_of(row, TODAY)
    assert (result["release"], result["state"], result["display"]) == ("2012-r2", "unsupported", "Windows Server 2012 R2 (LTSC)")


def test_display_names():
    assert os_eol.status_of(banner_row("ubuntu", "16.04"), TODAY)["display"] == "Ubuntu 16.04 (LTS)"
    assert os_eol.status_of({"os_name": "Windows 11 Enterprise", "details": {"osVersion": "10.0 (26100)"}}, TODAY)["display"] == "Windows 11 24H2 (E)"
    assert os_eol.status_of({"os_name": "Windows Server 2019 Standard"}, TODAY)["display"] == "Windows Server 2019 (LTSC)"
    assert os_eol.status_of(banner_row("debian", "99"), TODAY)["display"] == "Debian 99"
    assert os_eol.status_of(banner_row("freebsd", None), TODAY)["display"] == "FreeBSD"


def test_a_known_product_with_an_unknown_release_says_so():
    result = os_eol.status_of(banner_row("freebsd", None), TODAY)
    assert (result["product"], result["state"], result["release"]) == ("freebsd", "unknown_release", None)
    assert os_eol.status_of(banner_row("debian", "99"), TODAY)["state"] == "unknown_release"
    assert os_eol.status_of({"os_name": "Windows 10 Pro", "details": {"osVersion": "10.0 (99999)"}}, TODAY)["state"] == "unknown_release"


def test_no_product_says_nothing():
    assert os_eol.status_of({"os_name": "Example OS 4"}, TODAY) is None
    assert os_eol.status_of({}, TODAY) is None


def test_an_override_wins_and_can_add_a_release():
    os_eol._cache["overrides"] = {("ubuntu", "16.04"): (date(2021, 4, 2), date(2028, 4, 30), "Legacy support contract"),
                                  ("debian", "99"): (date(2030, 1, 1), None, "")}
    result = os_eol.status_of(banner_row("ubuntu", "16.04"), TODAY)
    assert (result["state"], result["eoesFrom"], result["override"]) == ("extended", "2028-04-30", "Legacy support contract")
    assert os_eol.status_of(banner_row("debian", "99"), TODAY)["state"] == "supported"


def doc(*releases):
    return {"result": {"releases": [{"name": n, "label": n, "eolFrom": e, "eoesFrom": None, "isLts": False} for n, e in releases]}}


def test_parse_releases_keeps_only_clean_names_and_dates():
    rows = os_eol.parse_releases(doc(("22.04", "2027-06-01"), ("bad name<script>", "2020-01-01"), ("1", "not a date")))
    assert rows == [("22.04", "22.04", None, date(2027, 6, 1), None, False), ("1", "1", None, None, None, False)]
    with pytest.raises(ValueError):
        os_eol.parse_releases({"error": "nope"})


class Pool:
    def __init__(self):
        self.status = []
        self.copied = None

    def acquire(self):
        pool = self

        class Conn:
            async def execute(self, sql, *args):
                return None

            async def fetch(self, sql, *args):
                return []

            async def fetchval(self, sql, *args):
                return None

            async def copy_records_to_table(self, table, records, columns):
                pool.copied = records

            def transaction(self):
                class T:
                    async def __aenter__(self):
                        return None

                    async def __aexit__(self, *a):
                        return False
                return T()

        class Ctx:
            async def __aenter__(self):
                return Conn()

            async def __aexit__(self, *exc):
                return False
        return Ctx()


def test_a_failed_sync_records_the_reason_and_keeps_the_copy(monkeypatch):
    recorded = []

    async def record(conn, method, counts=None, error=None, merge=False):
        recorded.append((method, counts, error))
    monkeypatch.setattr(os_eol.discovery_status, "record", record)
    pool = Pool()

    def answer(request):
        return httpx.Response(503, text="down") if request.url.path.endswith("/debian") else httpx.Response(
            200, json=doc(("1", "2020-01-01")))
    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    result = asyncio.run(os_eol.sync(pool, client, gap=0))
    assert result == {"error": "debian: HTTP 503 from https://endoflife.date"}
    assert recorded == [("os_eol_sync", None, "debian: HTTP 503 from https://endoflife.date")] and pool.copied is None

    def timeout(request):
        raise httpx.ConnectTimeout("slow")
    recorded.clear()
    asyncio.run(os_eol.sync(pool, httpx.AsyncClient(transport=httpx.MockTransport(timeout)), gap=0))
    assert recorded[0][2] == "timeout reaching https://endoflife.date"


def test_a_good_sync_replaces_the_copy(monkeypatch):
    recorded = []

    async def record(conn, method, counts=None, error=None, merge=False):
        recorded.append((method, counts, error))
    monkeypatch.setattr(os_eol.discovery_status, "record", record)
    pool = Pool()
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=doc(("1", "2020-01-01"), ("2", None)))))
    counts = asyncio.run(os_eol.sync(pool, client, gap=0))
    assert counts == {"products": len(os_eol.PRODUCTS), "releases": 2 * len(os_eol.PRODUCTS)}
    assert len(pool.copied) == 2 * len(os_eol.PRODUCTS) and recorded[0][2] is None
    json.dumps(recorded)
