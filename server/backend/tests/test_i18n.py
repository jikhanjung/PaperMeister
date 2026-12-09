"""The web in Korean and English (English is the source; locale/ko holds the Korean)."""
from assistant import worker
from assistant.models import Turn
from pmserver import i18n

from .test_chat import fake_run, send, sign_in


def test_every_string_has_korean_and_the_mo_is_current():
    assert i18n.problems() == []


def test_korean_by_default_english_by_browser_or_choice(client, users):
    sign_in(client)
    page = client.get('/library').content.decode()
    assert '내 라이브러리' in page and 'lang="ko"' in page
    page = client.get('/library', HTTP_ACCEPT_LANGUAGE='en-US,en;q=0.9').content.decode()
    assert 'My library' in page and '내 라이브러리' not in page and 'lang="en"' in page
    # The header's switch: a cookie, back to the same page, which then wins over the browser.
    r = client.post('/lang', {'language': 'en', 'next': '/ask'})
    assert r.status_code == 302 and r['Location'] == '/ask'
    page = client.get('/ask', HTTP_ACCEPT_LANGUAGE='ko').content.decode()
    assert 'New conversation' in page and '"thinking": "Thinking\\u2026"' in page


def test_errors_are_stored_as_ids_and_shown_in_the_readers_language(client, users):
    sign_in(client)
    j = send(client).json()
    worker.run_turn(worker.claim_next(), run=fake_run(fail='Codex gave no answer.\nexit 1: boom'))
    assert Turn.objects.get().error.startswith('Codex gave no answer.')
    assert client.get(f"/ask/turn/{j['turn']['id']}").json()['error'] == 'Codex가 답을 내지 못했습니다.\nexit 1: boom'
    en = client.get(f"/ask/turn/{j['turn']['id']}", HTTP_ACCEPT_LANGUAGE='en').json()
    assert en['error'] == 'Codex gave no answer.\nexit 1: boom'
    assert send(client, question='', ).json()['error'] == '질문을 적어 주세요.'


def test_the_upload_page_still_reports_a_missing_file(client, users):
    sign_in(client)
    r = client.post('/upload', {})
    assert 'PDF 파일을 고르세요.' in r.content.decode()
