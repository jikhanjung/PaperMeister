"""Is a DOI printed in the document's own text? (devlog 120)

The automatic fill writes a DOI only when it is. On 2026-12-03, Qwen filled 36
empty DOI slots across 442 older papers: 14 of those DOIs did not exist and 3
belonged to other papers. All but 2 of the bad ones were absent from the text,
while 18 of the 19 good ones were present. Papers from before DOIs existed
don't print one, and the model invents a plausible DOI in its place.

Pure: takes the texts, so the desktop (Passage rows) and the server (its own
Passage table) share one judgement.
"""
import html
import re
from collections.abc import Iterable

_TAG = re.compile(r'<[^>]+>')
_SPACE = re.compile(r'\s+')


def doi_is_printed(doi: str, texts: Iterable[str | None]) -> bool:
    """Spaces, line breaks, case and the OCR's HTML tags/escapes are ignored."""
    want = _SPACE.sub('', (doi or '').lower())
    if not want:
        return False
    for text in texts:
        raw = (text or '').lower()
        if want in _SPACE.sub('', raw) or want in _SPACE.sub('', html.unescape(_TAG.sub('', raw))):
            return True
    return False
