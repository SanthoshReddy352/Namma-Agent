"""Credential Manager caps a credential at 2,560 bytes (UTF-16): long values are split."""
from __future__ import annotations

from namma_agent.core import secrets as S


class FakeCredMan(S.CredManBackend):
    """CredManBackend with the Win32 calls replaced by a dict enforcing the real cap."""

    def __init__(self):
        self.d = {}

    def _write(self, key, value):
        if len(value.encode("utf-16-le")) > 2560:
            return False
        self.d[key] = value
        return True

    def _read(self, key):
        return self.d.get(key)

    def _delete(self, key):
        return self.d.pop(key, None) is not None


def test_long_values_are_split_and_rejoined():
    b = FakeCredMan()
    big = "a" * 3000 + "é" * 500
    assert b.set("TOK", big) and b.get("TOK") == big
    assert len([k for k in b.d if k.startswith("TOK__P")]) == 3


def test_shrinking_and_deleting_leave_no_parts_behind():
    b = FakeCredMan()
    b.set("TOK", "x" * 4000)
    b.set("TOK", "y" * 1300)
    assert b.get("TOK") == "y" * 1300 and "TOK__P3" not in b.d and "TOK__P4" not in b.d
    b.set("TOK", "short")
    assert b.get("TOK") == "short" and not [k for k in b.d if "__P" in k]
    b.set("TOK", "z" * 5000)
    assert b.delete("TOK") and b.d == {}


def test_a_missing_part_reads_as_missing():
    b = FakeCredMan()
    b.set("TOK", "q" * 3000)
    del b.d["TOK__P2"]
    assert b.get("TOK") is None
