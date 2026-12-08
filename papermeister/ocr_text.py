"""OCR result → page texts → passages, and the coverage rule a result must meet.

Pure functions, no DB: the desktop (`text_extract`) and the server's pipeline
(server/backend) both use them, so a page is split into the same passages on
either side (devlog 20261207_P01, "코어 나눠 쓰기").
"""

#: The share of a document the OCR must actually come back with. The server
#: reports how many pages it managed, and a run that captured a fiftieth of a
#: book is not a partial success — it is a failure that happens to have text in
#: it, which is the shape that gets mistaken for one.
MIN_PAGE_COVERAGE = 0.5


class IncompleteOCR(Exception):
    """The OCR came back too short to accept."""


def check_coverage(raw_result: dict, had_pages: int = 0) -> None:
    """Raise IncompleteOCR if the result covers less than MIN_PAGE_COVERAGE of
    the document, or fewer pages than the result it would replace (`had_pages`)."""
    total = int(raw_result.get('total_pages') or 0)
    done = int(raw_result.get('done_pages') or 0)
    if total and done < total * MIN_PAGE_COVERAGE:
        raise IncompleteOCR(
            f'OCR returned {done} of {total} pages '
            f'({done / total:.0%}) — refusing to replace the existing text')
    got = len(raw_result.get('pages') or [])
    if had_pages and got < had_pages:
        raise IncompleteOCR(
            f'OCR returned {got} pages where the '
            f'cached result has {had_pages} — refusing to replace it with less')


def pages_from_raw(raw_result: dict) -> list[tuple[int, str]]:
    """(1-based page number, text) for each page with text in a raw OCR result."""
    pages = []
    for page_data in raw_result.get('pages', []):
        text = (
            page_data.get('markdown')
            or page_data.get('text')
            or ''
        ).strip()
        page_num = page_data.get('page', 0) + 1  # 0-based → 1-based
        if text:
            pages.append((page_num, text))
    return pages


def split_into_passages(text, min_length=50):
    """Split page text into paragraph-level passages."""
    paragraphs = text.split('\n\n')
    passages = []
    current = []

    for p in paragraphs:
        p = p.strip()
        if not p:
            continue
        current.append(p)
        joined = '\n'.join(current)
        if len(joined) >= min_length:
            passages.append(joined)
            current = []

    if current:
        joined = '\n'.join(current)
        if len(joined.strip()) > 10:
            passages.append(joined)

    if not passages and len(text.strip()) > 10:
        passages = [text.strip()]

    return passages
