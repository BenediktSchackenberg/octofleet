"""NVD entries that name every version of a product: when such a match is not counted.

NVD's CPE match `cpe:2.3:a:mozilla:firefox:*:...` without versionStart/End means "every version". For old records
that NVD analysed once and never again (CVE-2007-2176, CVE-2003-1492 and ~15 more for Firefox, CRIME/BREACH for
Chrome) the match is literally correct for every later release, but no update fixes it: the finding never closes
and buries the real ones. Range-only matchers (Tenable, Qualys) never report such entries; Dependency-Track and
Grype report them and leave them to the admin (suppressions, ignore rules).

The rule here is in between and data-driven (no CVE or product list): a finding stays open unless all of these hold,
and then it is listed apart with its reason - never deleted, never silently dropped:

1. unbounded: every vulnerable criterion of the product that matches the installed version is `*` (or empty)
   without a version range. An exact version or a range that contains the version keeps it bounded.
2. old: the CVE was published more than GRACE_DAYS ago - a new CVE without a range is often one NVD has not
   finished (no fix known yet), as with open ranges of rolling distributions (_bounded_product_match).
3. maintained: NVD recorded version ranges or exact versions for the product in CVEs published after this one - it
   keeps the product's records, so a bare `*` on an old one is a leftover, not a decision.
4. newer: the installed version is newer than every version NVD named for the product (exact versions and range
   bounds of its CVEs) up to the CVE's publication - it did not exist when the CVE was published,
5. by far: NVD itself names at least MIN_NEWER_LINES release lines (major versions) between that version and the
   installed one - far beyond any support window, so a flaw in every version would have been fixed or re-analysed in
   one of them. A real CVE that stays unfixed in a slow-moving product keeps counting (QEMU CVE-2023-1386: NVD knew
   8.1 then, 11.0.50 is installed - two release lines in between).

The version history comes from the product's CVEs in the local store (one read per product during a scan); with the
NVD API fallback it is built from the CVEs NVD returned for the version, which name fewer versions (more stays open).
"""
from __future__ import annotations

import bisect
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from vulnerability_store import MATCH_KEYS, _unescape, match_applies, version_key

GRACE_DAYS = 365
MIN_NEWER_LINES = 10
RULE = "every_version"


def _product_matches(configurations: list, product: list[str]) -> Iterable[dict]:
    """The vulnerable CPE matches naming the product (criteria parts 2:5 = part, vendor, product)."""
    def walk(node: dict):
        for match in node.get("cpeMatch") or []:
            criteria = (match.get("criteria") or "").split(":")
            if match.get("vulnerable") and len(criteria) == 13 and criteria[2:5] == product:
                yield match
        for child in node.get("children") or []:
            yield from walk(child)
    for configuration in configurations or []:
        for node in configuration.get("nodes") or []:
            yield from walk(node)


def _bounded(match: dict) -> bool:
    return (match.get("criteria") or "").split(":")[5] not in ("*", "") or any(match.get(k) for k in MATCH_KEYS)


def unbounded(configurations: list, cpe_name: str) -> bool:
    """Whether the CVE names the installed version only through "every version" entries."""
    target = cpe_name.split(":")
    if len(target) != 13:
        return False
    applying = [m for m in _product_matches(configurations, target[2:5]) if match_applies(m, target)]
    return bool(applying) and not any(_bounded(m) for m in applying)


def _named_versions(configurations: list, product: list[str]) -> tuple[list[str], bool]:
    """Versions a CVE names for the product (exact versions, range bounds) and whether it bounds any entry."""
    names, bounded = [], False
    for match in _product_matches(configurations, product):
        version = match["criteria"].split(":")[5]
        if version not in ("*", "-", ""):
            names.append(_unescape(version))
        names.extend(match[k] for k in MATCH_KEYS if match.get(k))
        bounded = bounded or _bounded(match)
    return names, bounded


def _line(version: str) -> Optional[int]:
    """The release line (first number) of a version, or None."""
    key = version_key(version)
    return key[0][1] if key and key[0][0] == 1 else None


def _utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class History:
    """A product's versions over time, from its CVEs: the newest version named up to a date and how many CVEs
    published after a date bound the product."""

    def __init__(self, cves: Iterable[tuple[Optional[datetime], list]], cpe_name: str):
        product = cpe_name.split(":")[2:5]
        named, bounded, lines = [], [], set()
        for published, configurations in cves:
            published = _utc(published)
            if published is None:
                continue
            names, is_bounded = _named_versions(configurations, product)
            lines.update(line for line in map(_line, names) if line is not None)
            if names:
                named.append((published, max(names, key=version_key)))
            if is_bounded:
                bounded.append(published)
        named.sort(key=lambda item: item[0])
        self._dates = [published for published, _ in named]
        self._newest: list[str] = []          # newest version named up to each date
        for _, version in named:
            if not self._newest or version_key(version) > version_key(self._newest[-1]):
                self._newest.append(version)
            else:
                self._newest.append(self._newest[-1])
        self._bounded = sorted(bounded)
        self._lines = sorted(lines)

    def lines_between(self, older: Optional[str], newer: str) -> int:
        """Release lines NVD names after `older`'s line up to `newer`'s (all up to it without `older`)."""
        low, high = _line(older) if older else None, _line(newer)
        if high is None:
            return 0
        start = bisect.bisect_right(self._lines, low) if low is not None else 0
        return bisect.bisect_right(self._lines, high) - start

    def known_at(self, when: datetime) -> Optional[str]:
        index = bisect.bisect_right(self._dates, _utc(when))
        return self._newest[index - 1] if index else None

    def bounded_after(self, when: datetime) -> int:
        return len(self._bounded) - bisect.bisect_right(self._bounded, _utc(when))


def assess(configurations: list, published: Optional[datetime], cpe_name: str, history: History,
           now: Optional[datetime] = None) -> Optional[dict]:
    """Why a match is not counted (stored as the finding's unbounded_match), or None: it counts."""
    published = _utc(published)
    if published is None or not unbounded(configurations, cpe_name):
        return None
    now = now or datetime.now(timezone.utc)
    if now - published < timedelta(days=GRACE_DAYS):
        return None
    later = history.bounded_after(published)
    if not later:
        return None
    known = history.known_at(published)
    installed = _unescape(cpe_name.split(":")[5])
    if known is not None and version_key(installed) <= version_key(known):
        return None
    lines = history.lines_between(known, installed)
    if lines < MIN_NEWER_LINES:
        return None
    return {"rule": RULE, "product": cpe_name.split(":")[4], "published": published.date().isoformat(),
            "known_version": known, "later_bounded": later, "newer_lines": lines}


def reason_text(doubt: dict, software: str, version: str) -> str:
    """The English reason for the API (the UI builds its own from the same fields)."""
    known = doubt.get("known_version")
    year = (doubt.get("published") or "")[:4]
    newest = f"the newest version NVD named by then was {known}" if known else "NVD named no version of it by then"
    return (f"NVD lists every version of {software} for this {year} CVE, without a version range; {newest}, and "
            f"{version} is {doubt.get('newer_lines', 0)} release lines later. NVD gave version ranges to "
            f"{doubt.get('later_bounded', 0)} later CVEs of the product. Not counted.")
