"""SSHFP counts only with a DNSSEC-validated answer (the AD flag of a validating resolver): a matching record approves,
validated records of the key's algorithm that do not match stop the job, anything without AD does not count."""
import asyncio
import base64
import hashlib
from types import SimpleNamespace
from unittest import mock

import dns.flags

import push_keys
import push_sshfp


def key_and_records():
    line = push_keys.generate()[1]
    blob = base64.b64decode(line.split()[1])
    return line, [(4, 2, hashlib.sha256(blob).digest()), (4, 1, hashlib.sha1(blob).digest())]


def test_a_validated_matching_record_approves_and_a_validated_other_one_stops():
    line, records = key_and_records()
    assert push_sshfp.verdict(line, True, records) == "approved"
    assert push_sshfp.verdict(line, True, [(4, 2, b"\0" * 32)]) == "mismatch"
    # records only for another algorithm (RSA): they say nothing about this Ed25519 key
    assert push_sshfp.verdict(line, True, [(1, 2, b"\0" * 32)]) is None


def test_without_dnssec_validation_sshfp_does_not_count():
    line, records = key_and_records()
    assert push_sshfp.verdict(line, False, records) is None


def test_the_query_asks_for_validation_and_reads_the_ad_flag():
    line, records = key_and_records()
    seen = {}

    def answer(flags):
        rrset = [SimpleNamespace(algorithm=a, fp_type=t, fingerprint=f) for a, t, f in records]
        return SimpleNamespace(response=SimpleNamespace(flags=flags), rrset=rrset)

    class Resolver:
        def __init__(self, configure=True):
            self.nameservers = []

        def use_edns(self, edns, ednsflags, payload):
            seen["do"] = bool(ednsflags & dns.flags.DO)

        def resolve(self, name, rdtype, raise_on_no_answer=False):
            seen["ad"] = bool(self.flags & dns.flags.AD)
            seen["name"] = name
            return answer(seen["reply"])

    with mock.patch("dns.resolver.Resolver", Resolver), mock.patch.dict("os.environ", {"OCTOFLEET_DNSSEC_RESOLVER": "192.0.2.53"}):
        seen["reply"] = dns.flags.QR | dns.flags.RD | dns.flags.RA | dns.flags.AD
        assert asyncio.run(push_sshfp.check(["srv-01", "192.0.2.21", "srv-01.example.com"], line)) == ("approved", "srv-01.example.com")
        assert seen == {"do": True, "ad": True, "name": "srv-01.example.com", "reply": seen["reply"]}
        seen["reply"] = dns.flags.QR | dns.flags.RD | dns.flags.RA  # a resolver that does not validate: no AD
        assert asyncio.run(push_sshfp.check(["srv-01.example.com"], line)) == (None, None)


def test_only_dns_names_are_asked():
    assert push_sshfp.dns_names(["srv-01", "192.0.2.21", "2001:db8::7", "SRV-01.example.com", "srv-01.example.com", None]) \
        == ["srv-01.example.com"]
