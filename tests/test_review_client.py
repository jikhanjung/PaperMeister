"""papermeister.review_client: what a review reply must be to be taken, and undoing one."""
import copy

import pytest

from papermeister import review_client as rc

P0 = '<div data-bbox="1 2 3 4" data-label="Text"><p>The 𝛼 <i>Liostrocus</i> and <i>Liostracus</i>, Redlichinidae.</p></div>'
SENT = {'pdf': 'x.pdf', 'total_pages': 2, 'pages': [{'page': 0, 'markdown': P0, 'extra': 1}, {'page': 1, 'markdown': 'b'}]}


def item(old, new, status='applied', text=P0, page=0, **kw):
    return {'page': page, 'offset': text.index(old), 'old': old, 'cand': new, 'new': new, 'status': status, **kw}


def job(items, text=P0, sent=SENT):
    """What the wrapper answers: its own corrected pages, with new offsets."""
    out, shift = text, 0
    for it in sorted((i for i in items if i['status'] == 'applied'), key=lambda i: i['offset']):
        at = it['offset'] + shift
        out = out[:at] + it['new'] + out[at + len(it['old']):]
        it['new_offset'] = at
        shift += len(it['new']) - len(it['old'])
    ocr = copy.deepcopy(sent)
    ocr['pages'][0]['markdown'] = out
    review = {'review_version': 'j1/f1/default@1+paleo@1', 'items': items, 'unknown': 'kept'}
    return {'status': 'done', 'review': review, 'ocr': {**ocr, 'review': review}}


def test_corrections_are_made_and_can_be_undone():
    reply = job([item('Redlichinidae', 'Redlichiinidae'), item('Liostrocus', 'Liostracus'),
                 item('The', 'Tha', status='kept')])
    fixed = rc.corrected(SENT, reply)
    assert '𝛼 <i>Liostracus</i> and <i>Liostracus</i>, Redlichiinidae.' in fixed['pages'][0]['markdown']
    assert fixed['pages'][0]['extra'] == 1 and fixed['review']['unknown'] == 'kept'
    assert SENT['pages'][0]['markdown'] == P0                       # what was sent is untouched
    assert rc.reverted(fixed) == SENT
    assert rc.text_digest(rc.reverted(fixed)) == rc.text_digest(SENT) != rc.text_digest(fixed)


def test_a_correction_spread_to_the_words_other_places_is_made_and_undone_at_each():
    """wrapper 0.3.25, signal taxon_dict: judged once, one item per place; `same_as` points at the judged one."""
    text = '<p>Liostrocus, then <i>Liostrocus</i>; Liostrocus.</p>'
    sent = {'pages': [{'page': 0, 'markdown': text}]}
    places = [i for i in range(len(text)) if text.startswith('Liostrocus', i)]
    judged = item('Liostrocus', 'Liostracina', text=text, signal='taxon_dict', bbox=[1, 2, 3, 4], same_as=None)
    items = [judged] + [{**judged, 'offset': at, 'bbox': None, 'same_as': 0} for at in places[1:]]
    fixed = rc.corrected(sent, job(items, text=text, sent=sent))
    assert fixed['pages'][0]['markdown'] == text.replace('Liostrocus', 'Liostracina')
    assert rc.reverted(fixed) == sent


def break_ocr(j):
    j['ocr']['pages'][1]['markdown'] = 'something else'


def break_pages(j):
    j['ocr']['pages'].pop()


def break_offset(j):
    j['review']['items'][0]['offset'] += 1


def break_tag(j):
    j['review']['items'][0]['new'] = 'Lio<b>'


def break_page(j):
    j['review']['items'][0]['page'] = 7


def break_version(j):
    del j['review']['review_version']


def break_item(j):
    del j['review']['items'][0]['old']


def break_no_ocr(j):
    del j['ocr']


@pytest.mark.parametrize('damage', [break_ocr, break_pages, break_offset, break_tag, break_page, break_version,
                                    break_item, break_no_ocr])
def test_a_reply_that_does_not_add_up_is_refused(damage):
    reply = job([item('Liostrocus', 'Liostracus')])
    damage(reply)
    with pytest.raises(rc.ReviewMismatch):
        rc.corrected(SENT, reply)


def test_overlapping_corrections_are_refused():
    reply = job([item('Liostrocus', 'Liostracus')])
    reply['review']['items'].append({**reply['review']['items'][0], 'old': 'Liostro', 'new': 'Liostra'})
    with pytest.raises(rc.ReviewMismatch):
        rc.corrected(SENT, reply)


def test_a_text_changed_since_its_review_is_not_undone_by_offset():
    fixed = rc.corrected(SENT, job([item('Liostrocus', 'Liostracus')]))
    fixed['pages'][0]['markdown'] = 'new start ' + fixed['pages'][0]['markdown']
    with pytest.raises(rc.ReviewMismatch):
        rc.reverted(fixed)


def test_a_caption_is_corrected_only_where_the_word_stands_once():
    items = [item('Liostrocus', 'Liostracus'), item('Redlichinidae', 'Redlichiinidae', status='kept')]
    assert rc.correct_words('1, Liostrocus sp.; Redlichinidae', items) == '1, Liostracus sp.; Redlichinidae'
    assert rc.correct_words('Liostrocus, Liostrocus', items) == 'Liostrocus, Liostrocus'
    assert rc.correct_words('Liostrocusella', items) == 'Liostrocusella'


class Http:
    def __init__(self, status, body):
        self.status_code, self.body, self.text, self.calls = status, body, str(body), []

    def post(self, url, files, data, timeout):
        self.calls.append((url, files['ocr_json'][1], data))
        return self

    def get(self, url, timeout):
        return self

    def json(self):
        return self.body

    def raise_for_status(self):
        pass


def test_the_client_speaks_the_contract(tmp_path):
    pdf = tmp_path / 'a.pdf'
    pdf.write_bytes(b'%PDF')
    http = Http(200, {'job_id': 'j', 'status': 'queued'})
    c = rc.ReviewClient('http://w:8080/', 'me', http)
    assert c.submit(str(pdf), {**SENT, 'review': {'old': 1}}, priority='backfill')['job_id'] == 'j'
    url, body, data = http.calls[0]
    assert url == 'http://w:8080/tasks/review' and b'"review"' not in body
    assert data == {'client_id': 'me', 'priority': 'backfill', 'profile': 'paleo', 'apply': 'true'}
    with pytest.raises(rc.ReviewRejected):
        rc.ReviewClient('http://w', 'me', Http(400, {})).submit(str(pdf), SENT)
    with pytest.raises(rc.ReviewGone):
        rc.ReviewClient('http://w', 'me', Http(404, {})).poll('j')
    with pytest.raises(rc.requests.RequestException):
        rc.ReviewClient('http://w', 'me', Http(200, {'status': 'odd'})).poll('j')
