# Status and failure messages

[Discovery](README.md) › Status and failure messages

No method fails silently. **Settings → Discovery → Status** lists each method with its last run, what that run
found and the last error with its reason; **Fleet → Discovered** shows one line for each method whose last run
failed (*AD source Example domain failed: certificate not trusted ... - see Settings → Discovery*). Run counts are
written once per run or report, never per device.

| Method | Result shown | Message | Cause | Fix |
|---|---|---|---|---|
| AD source | *N computers (full scan) from dc01.example.com* | the scan's error, e.g. *certificate not trusted* | see [Troubleshooting](active-directory.md#troubleshooting) | see there |
| Passive neighbor discovery | *N reports, N neighbors saved, N skipped* | - | *skipped*: the agent reported a public or IPv6 address, or no MAC | nothing; only private IPv4 neighbors are kept |
| Active subnet probe | *10.0.0.0/24: N of 256 addresses answered* | *RuntimeError: ...* | the run broke off (the reason is the error) | fix the cause, queue the subnet again |
| Reverse DNS | *N of M named, N without PTR record, N lookups failed (N timeout)* | *every lookup failed: timeout* / *servfail* / *no_resolver* | the server's DNS server does not answer, answers SERVFAIL or refuses, or none is configured | check the server's (container's) DNS configuration; failed lookups are asked again after an hour |
| SSH banner | *N of M sent a banner, N open without a banner (timeout), N closed or reset* | - | *timeout*: a service on port 22 that is not SSH, or a slow one; *reset*: a server that drops unknown peers | nothing; the row says which |
| MAC vendor data (IEEE) | *MA-L: N, MA-M: N, MA-S: N* | *timeout reaching https://standards-oui.ieee.org* / *MA-L: HTTP 503 ...* / *MA-L listing has only N rows* | no internet access from the backend, a proxy, an error page instead of the listing | allow the host, or `OUI_SYNC=off` to use the snapshot; the previous copy stays in use |
| OS end-of-life data | *N releases of 11 products* | *timeout reaching https://endoflife.date* / *debian: HTTP 503 ...* / *debian: no releases in the answer* | as above, or a changed API | as above with `OS_EOL_SYNC=off`; the previous copy stays in use |
| PXE self-registration | *N network boots, N new systems* | *a registration without mac_address was refused* | a boot script sent no MAC | fix the boot script's register call |
