"""How a page was read (`truncated`, `temperature`, `backend`, `model`) is kept, and not sent to the review."""
import pytest

from papermeister import ocr, review_client

pytestmark = pytest.mark.unit


def test_collect_keeps_them_when_the_wrapper_says():
    job = {'total_pages': 3, 'pages': [
        {'page': 0, 'status': 'ok', 'markdown': 'a', 'truncated': True, 'temperature': 1.0,
         'backend': 'paleoserver', 'model': 'chandra-ocr-2-Q8_0', 'other': 1},
        {'page': 1, 'status': 'ok', 'markdown': 'b', 'truncated': None, 'temperature': None},
        {'page': 2, 'status': 'ok', 'markdown': 'c'}]}
    pages, total = ocr.wrapper_collect(job)
    assert total == 3
    assert pages[0] == {'page': 0, 'markdown': 'a', 'truncated': True, 'temperature': 1.0,
                        'backend': 'paleoserver', 'model': 'chandra-ocr-2-Q8_0'}
    assert pages[1] == {'page': 1, 'markdown': 'b', 'truncated': None, 'temperature': None}
    assert pages[2] == {'page': 2, 'markdown': 'c'}


def test_the_review_gets_the_text_without_them():
    raw = {'total_pages': 1, 'review': {'x': 1},
           'pages': [{'page': 0, 'markdown': 'a', 'truncated': True, 'temperature': 0.3,
                      'backend': 'b', 'model': 'm'}]}
    assert review_client.to_send(raw) == {'total_pages': 1, 'pages': [{'page': 0, 'markdown': 'a'}]}
    assert raw['pages'][0]['truncated'] is True
