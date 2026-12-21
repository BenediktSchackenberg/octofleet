# Status and failure messages

[Discovery](README.md) › Status and failure messages

No method fails silently. **Settings → Discovery → Status** lists each method with its last run, what that run
found (one short line; the breakdown on expand) and the
last error with its reason (at most two lines, the full text on hover and on the method's page; each method page
shows the status of its own methods). **Fleet → Discovered** and the overview's cards show one short line for each
method whose last run failed (*AD source Example domain: last run failed - see Settings → Discovery*), the full
error on hover and behind the link. Run counts are
written once per run, never per device.

**Counted methods** (passive neighbor discovery, PXE) have no single run: each agent report or registration counts.
Their line says what is true now - *112 devices seen by 24 agents* (the neighbor rows and the agents that reported in
the last 24 hours), *2 devices registered by network boot* - and on expand the last 24 hours (*Last 24 h: 96 reports
- 96 filtered: 90 broadcast, ...*) and the lifetime totals, labelled *Entries processed since <date>*: every report
lists the agent's whole neighbor table again, so these add up to far more than the devices and are no device count.
The counts are kept in the backend's memory and written at most once a minute (an hourly bucket per method,
`discovery_method_counts`, kept 8 days, and the lifetime totals) - not one update of one row per report. Until the
buckets hold a whole day (the first 24 hours after the upgrade that added them), the line says since when instead:
*Since 12/18/2026, 6:44 PM: 148 reports*. That time is stored, so a restart does not move it.

Each run also keeps how long it took (*took 3 min*) and how many runs failed in a row (*last run failed (4 in a
row)*). After **3 failed runs in a row** a method raises the alert event *Discovery: a method failed 3 times in a
row* (`discovery_method_failing`, Alerts → rules, with the method, the count and the last error in words), once:
again only after a run succeeded and it fails three times again - like Defender's "sensor health" alerts and
ConfigMgr's component status thresholds, so a broken source is not noticed only weeks later.

**A scan that never finishes is ended, not forgotten.** An AD scan whose backend process restarted is ended at
the next start of that process with *the scan was interrupted by a backend restart; the next scan runs on
schedule*; one still running after 4 hours (another process died, or a domain controller stopped answering
mid-scan) with *the scan did not finish within 4 hours (started ... UTC) ...*. Both count as a failed run. Subnet
probes resume instead (see [Active subnet probe](subnet-probe.md)).

| Method | Result shown | Message | Cause | Fix |
|---|---|---|---|---|
| AD source | *N computers (full scan) from dc01.example.com* | the scan's error, e.g. *certificate not trusted* | see [Troubleshooting](active-directory.md#troubleshooting) | see there |
| Passive neighbor discovery | *N devices seen by N agents*; on expand the last 24 h and the entries processed since a date (saved, skipped) | - | *skipped*: the agent reported a public or IPv6 address, or no MAC | nothing; only private IPv4 neighbors are kept |
| Active subnet probe | *10.0.0.0/24: N of 256 addresses answered* | *RuntimeError: ...* | the run broke off (the reason is the error) | fix the cause, Resume the run |
| AD source | - | *the scan was interrupted by a backend restart* / *the scan did not finish within 4 hours* | the backend restarted or stopped mid-scan; a DC stopped answering | nothing for a restart; otherwise check the DC and the backend log |
| Discovery key | *N secrets: N on the current key, N re-encrypted, N cannot be decrypted* | *N of M stored secrets cannot be decrypted ...* / *... must be a Fernet key* | the key changed without `OCTOFLEET_DISCOVERY_KEY_PREVIOUS`; a malformed key | see [Rotating the key](operations.md#rotating-the-key) |
| Active subnet probe | - | *stopped after the max run time (N min) at address X of Y (ip); Resume continues from there* | the run took longer than the max run time | Resume, or raise the rate or the max run time |
| Active subnet probe | - | *N addresses of ... could not be probed: this server ran out of sockets (EMFILE)* | the backend's open file limit | lower *Connections at once*, or raise the container's `nofile` limit |
| Reverse DNS | *N of M named, N without PTR record, N lookups failed (N timeout)* | *every lookup failed: timeout* / *servfail* / *no_resolver* | the server's DNS server does not answer, answers SERVFAIL or refuses, or none is configured | check the server's (container's) DNS configuration; failed lookups are asked again after an hour |
| SSH banner | *N of M sent a banner, N open without a banner (timeout), N closed or reset* | - | *timeout*: a service on port 22 that is not SSH, or a slow one; *reset*: a server that drops unknown peers | nothing; the row says which |
| MAC vendor data (IEEE) | *MA-L: N, MA-M: N, MA-S: N* | *timeout reaching https://standards-oui.ieee.org* / *MA-L: HTTP 503 ...* / *MA-L listing has only N rows* | no internet access from the backend, a proxy, an error page instead of the listing | allow the host, or `OUI_SYNC=off` to use the snapshot; the previous copy stays in use |
| OS end-of-life data | *N releases of 11 products* | *timeout reaching https://endoflife.date* / *debian: HTTP 503 ...* / *debian: no releases in the answer* | as above, or a changed API | as above with `OS_EOL_SYNC=off`; the previous copy stays in use |
| PXE self-registration | *N network boots, N new systems* | *a registration without mac_address was refused* | a boot script sent no MAC | fix the boot script's register call |
