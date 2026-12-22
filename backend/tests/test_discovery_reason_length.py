"""A discovery failure's reason is stored whole; only a very long one is cut, after a word and marked with "..."."""
from discovery_status import REASON_MAX, clip_reason


def test_whole_up_to_the_limit():
    assert clip_reason("x" * REASON_MAX) == "x" * REASON_MAX
    assert clip_reason("") is None and clip_reason(None) is None


def test_cut_after_a_word():
    assert clip_reason("needs one from a Domain Controller", 27) == "needs one from a Domain..."
    assert clip_reason("needs one from a Domain Controller", 26) == "needs one from a Domain..."
    assert clip_reason("needs one from a Domain Controller", 25) == "needs one from a..."


def test_one_long_word_is_cut_too():
    assert clip_reason("x" * 50, 10) == "x" * 7 + "..."
