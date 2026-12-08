"""papermeister.ocr_text (shared by the desktop and the server) and ocr.configure()."""
import pytest

from papermeister import ocr, ocr_text, text_extract

pytestmark = pytest.mark.unit


def test_text_extract_still_offers_the_same_names():
    assert text_extract.split_into_passages is ocr_text.split_into_passages
    assert text_extract.IncompleteOCR is ocr_text.IncompleteOCR
    assert text_extract._pages_from_raw is ocr_text.pages_from_raw


def test_pages_and_passages():
    raw = {'pages': [{'page': 0, 'markdown': 'A' * 60 + '\n\n' + 'B' * 60}, {'page': 1, 'markdown': '  '},
                     {'page': 2, 'text': 'short text here'}]}
    pages = ocr_text.pages_from_raw(raw)
    assert [p for p, _ in pages] == [1, 3]
    assert ocr_text.split_into_passages(pages[0][1]) == ['A' * 60, 'B' * 60]


def test_coverage():
    ocr_text.check_coverage({'total_pages': 10, 'done_pages': 5, 'pages': [{}] * 5})
    with pytest.raises(ocr_text.IncompleteOCR, match='4 of 10'):
        ocr_text.check_coverage({'total_pages': 10, 'done_pages': 4})
    with pytest.raises(ocr_text.IncompleteOCR, match='less'):
        ocr_text.check_coverage({'total_pages': 10, 'done_pages': 10, 'pages': [{}] * 9}, had_pages=10)


def test_configure_uses_the_given_wrapper_and_client_id_not_preferences(monkeypatch, tmp_path):
    sent = {}

    class Resp:
        status_code = 200
        text = ''

        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            pass

        def json(self):
            return self.body

    def post(url, files, data, timeout):
        sent.update(url=url, data=data)
        return Resp({'job_id': 'j1', 'cached': False})

    monkeypatch.setattr(ocr.requests, 'post', post)
    monkeypatch.setattr(ocr.requests, 'get', lambda url, timeout: Resp({'total_pages': 3}))
    monkeypatch.setattr(ocr.pdfdoc, 'page_count', lambda path: 3)
    pdf = tmp_path / 'a.pdf'
    pdf.write_bytes(b'%PDF-1.4')
    try:
        ocr.configure(wrapper_url='http://wrapper:8080/', client_id='pmserver-test')
        assert ocr.wrapper_submit(str(pdf)) == ('j1', 3, False)
    finally:
        ocr.reset_config()
    assert sent['url'] == 'http://wrapper:8080/ocr' and sent['data']['client_id'] == 'pmserver-test'
