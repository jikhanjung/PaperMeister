"""papermeister.doi_guard — the pure DOI-printed check (devlog 120)."""
from papermeister.doi_guard import doi_is_printed


def test_found_through_spaces_case_tags_and_escapes():
    assert doi_is_printed('10.1666/0022-3360(2003)077', ['doi: 10.1666/ 0022-3360(2003)077<0001>'])
    assert doi_is_printed('10.1017/S0016756800', ['<p>DOI 10.1017/<b>s0016756800</b></p>'])
    assert doi_is_printed('10.1/a&b', ['see 10.1/a&amp;b'])


def test_not_printed_or_empty():
    assert not doi_is_printed('10.1/xyz', ['no doi here', None])
    assert not doi_is_printed('', ['10.1/xyz'])
