"""Keep legacy bcrypt password verification compatible with bcrypt 5."""

import bcrypt

from auth import verify_password


def test_legacy_password_longer_than_72_bytes_verifies():
    password = "a" * 72 + "legacy suffix"
    legacy_hash = bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=4)).decode()

    assert verify_password(password, legacy_hash)
    assert not verify_password("b" + password[1:], legacy_hash)


def test_legacy_password_truncates_bytes_not_characters():
    password = "a" * 71 + "é" + "legacy suffix"
    legacy_hash = bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=4)).decode()

    assert verify_password(password, legacy_hash)
