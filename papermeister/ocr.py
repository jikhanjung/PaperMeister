"""
RunPod OCR client for PaperMeister.

Sends PDF pages as base64 JPEG images to a Chandra2-vllm endpoint
on RunPod serverless, polls for results, and returns extracted text.

Environment variables (or .env in project root):
    RUNPOD_ENDPOINT_ID=...
    RUNPOD_API_KEY=...
"""

import base64
import io
import logging
import os
import time
from datetime import datetime

import requests

from . import pdfdoc
from .paths import LOG_DIR as _LOG_DIR

os.makedirs(_LOG_DIR, exist_ok=True)

logger = logging.getLogger('ocr')
logger.setLevel(logging.DEBUG)
if not logger.handlers:
    class _FlushHandler(logging.FileHandler):
        def emit(self, record):
            super().emit(record)
            self.stream.flush()
    _fh = _FlushHandler(os.path.join(_LOG_DIR, 'ocr.log'), encoding='utf-8')
    _fh.setFormatter(logging.Formatter(
        '%(asctime)s %(levelname)s %(message)s', datefmt='%Y-%m-%d %H:%M:%S',
    ))
    logger.addHandler(_fh)

_BASE_URL = None
_HEADERS = None
_BACKEND = None  # 'serverless', 'pod', or 'wrapper'
_POD_URL = None
_WRAPPER_URL = None
_CLIENT_ID = None   # set by configure(); otherwise the install's id from preferences


class PayloadTooLarge(Exception):
    pass


#: What to call each backend in text the user reads. Messages used to say
#: "RunPod" unconditionally, which is wrong for the two self-hosted backends
#: and confusing in the way that matters: it suggests work is leaving the
#: building when it is not.
BACKEND_LABELS = {
    'serverless': 'RunPod OCR',
    'pod': 'Direct vLLM OCR',
    'wrapper': 'Wrapper API OCR',
}


def backend_label() -> str:
    """Name of the configured backend, for messages.

    Reads the preference directly rather than going through `_ensure_config`:
    a label is wanted precisely when something is being reported, including
    when the backend is misconfigured and config would raise.
    """
    from .preferences import get_pref
    backend = get_pref('ocr_backend', 'serverless')
    return BACKEND_LABELS.get(backend, backend)


def is_serverless_mode() -> bool:
    """True when OCR goes out to RunPod rather than a server we host."""
    from .preferences import get_pref
    return get_pref('ocr_backend', 'serverless') == 'serverless'


def reset_config():
    """Clear cached config so next call re-reads from preferences."""
    global _BASE_URL, _HEADERS, _BACKEND, _POD_URL, _WRAPPER_URL, _CLIENT_ID
    _BASE_URL = None
    _HEADERS = None
    _BACKEND = None
    _POD_URL = None
    _WRAPPER_URL = None
    _CLIENT_ID = None


def configure(*, wrapper_url: str, client_id: str) -> None:
    """Use the wrapper at `wrapper_url` as `client_id`, without reading preferences.

    The server's pipeline calls this (it has no desktop preferences); the desktop
    keeps reading its preferences on first use.
    """
    global _BACKEND, _WRAPPER_URL, _CLIENT_ID
    reset_config()
    _BACKEND, _WRAPPER_URL, _CLIENT_ID = 'wrapper', wrapper_url.rstrip('/'), client_id


def _client_id() -> str:
    if _CLIENT_ID:
        return _CLIENT_ID
    from .preferences import get_client_id
    return get_client_id()


def _ensure_config():
    global _BASE_URL, _HEADERS, _BACKEND, _POD_URL, _WRAPPER_URL
    if _BACKEND is not None:
        return
    from .preferences import get_pref
    _BACKEND = get_pref('ocr_backend', 'serverless')
    logger.info('OCR backend: %s', _BACKEND)

    if _BACKEND == 'wrapper':
        _WRAPPER_URL = get_pref('ocr_pod_url', '')
        if not _WRAPPER_URL:
            logger.error('ocr_pod_url is empty (wrapper mode)')
            raise RuntimeError(
                'OCR Wrapper URL not configured. Set URL in Preferences.'
            )
        _WRAPPER_URL = _WRAPPER_URL.rstrip('/')
        logger.info('Wrapper URL configured: %s', _WRAPPER_URL)
    elif _BACKEND == 'pod':
        _POD_URL = get_pref('ocr_pod_url', '')
        if not _POD_URL:
            logger.error('ocr_pod_url is empty')
            raise RuntimeError(
                'OCR Pod URL not configured. Set ocr_pod_url in Preferences.'
            )
        _POD_URL = _POD_URL.rstrip('/')
        logger.info('Pod URL configured: %s', _POD_URL)
    else:
        endpoint_id = get_pref('runpod_endpoint_id', '')
        api_key = get_pref('runpod_api_key', '')
        if not endpoint_id or not api_key:
            raise RuntimeError(
                'RunPod credentials not configured. Set them in Preferences.'
            )
        _BASE_URL = f'https://api.runpod.ai/v2/{endpoint_id}'
        _HEADERS = {
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        }
        logger.info('RunPod URL: %s', _BASE_URL)


# ── Page rendering ───────────────────────────────────────────

def render_page(pdf_path: str, page_idx: int, dpi: int = 150, quality: int = 85) -> str:
    """Render a single PDF page to base64 JPEG."""
    img = pdfdoc.render_page(pdf_path, page_idx, dpi)

    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=quality)
    return base64.b64encode(buf.getvalue()).decode()


def render_pages(pdf_path: str, page_indices: list[int], dpi: int = 150) -> list[str]:
    """Render multiple pages to base64 JPEGs."""
    return [render_page(pdf_path, idx, dpi) for idx in page_indices]


# ── RunPod API ───────────────────────────────────────────────

def check_health() -> dict:
    _ensure_config()
    if _BACKEND == 'wrapper':
        url = f'{_WRAPPER_URL}/ocr'
        logger.debug('check_health (wrapper): GET %s', url)
        resp = requests.get(url, timeout=15)
        logger.debug('check_health (wrapper): %d', resp.status_code)
        resp.raise_for_status()
        return {'workers': {'idle': 1, 'running': 0, 'throttled': 0}}
    if _BACKEND == 'pod':
        url = f'{_POD_URL}/health'
        logger.debug('check_health: GET %s', url)
        resp = requests.get(url, timeout=15)
        logger.debug('check_health: %d', resp.status_code)
        resp.raise_for_status()
        return {'workers': {'idle': 1, 'running': 0, 'throttled': 0}}
    resp = requests.get(
        f'{_BASE_URL}/health',
        headers={'Authorization': _HEADERS['Authorization']},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def is_ready() -> bool:
    try:
        _ensure_config()
        if _BACKEND == 'wrapper':
            return _wrapper_health_check()
        if _BACKEND == 'pod':
            return _pod_health_check()
        h = check_health()
        w = h.get('workers', {})
        return (w.get('idle', 0) + w.get('running', 0)) > 0
    except Exception:
        return False


def get_worker_status() -> dict:
    """Return worker status from health check.

    Returns {'idle': int, 'running': int, 'throttled': int, 'ready': bool}.
    """
    try:
        _ensure_config()
        if _BACKEND == 'wrapper':
            ready = _wrapper_health_check()
            return {'idle': 1 if ready else 0, 'running': 0, 'throttled': 0, 'ready': ready}
        if _BACKEND == 'pod':
            ready = _pod_health_check()
            return {'idle': 1 if ready else 0, 'running': 0, 'throttled': 0, 'ready': ready}
        h = check_health()
        w = h.get('workers', {})
        return {
            'idle': w.get('idle', 0),
            'running': w.get('running', 0),
            'throttled': w.get('throttled', 0),
            'ready': (w.get('idle', 0) + w.get('running', 0)) > 0,
        }
    except Exception:
        return {'idle': 0, 'running': 0, 'throttled': 0, 'ready': False}


_workers_confirmed = False


def ensure_workers_ready(timeout: int = 300):
    """Check workers once per session. Raises on failure."""
    global _workers_confirmed
    if _workers_confirmed:
        return
    if not wake_and_wait(timeout=timeout):
        raise RuntimeError(f'{backend_label()} not ready after {timeout}s')
    _workers_confirmed = True


def wake_and_wait(timeout: int = 300, poll: float = 5.0) -> bool:
    """Wake up RunPod workers and wait until at least one is ready."""
    _ensure_config()
    if is_ready():
        return True

    # A self-hosted server has no cold start to trigger, and no _BASE_URL to
    # send the wake to — only RunPod gets poked. Either way we then poll.
    if not is_serverless_mode():
        return _poll_until_ready(timeout, poll)

    # Send a minimal request to trigger cold start
    try:
        requests.post(
            f'{_BASE_URL}/run',
            json={'input': {'wake': True}},
            headers=_HEADERS,
            timeout=15,
        )
    except Exception:
        pass

    return _poll_until_ready(timeout, poll)


def _poll_until_ready(timeout: int, poll: float) -> bool:
    """Wait for the backend to report a usable worker. False on timeout."""
    start = time.time()
    while time.time() - start < timeout:
        try:
            h = check_health()
            w = h.get('workers', {})
            if w.get('idle', 0) + w.get('running', 0) > 0:
                return True
        except Exception:
            pass
        time.sleep(poll)

    return False


def _submit_async(images_b64: list[str]) -> str:
    """Submit batch to /run, return job_id."""
    _ensure_config()
    resp = requests.post(
        f'{_BASE_URL}/run',
        json={'input': {'images_b64': images_b64}},
        headers=_HEADERS,
        timeout=30,
    )
    if resp.status_code == 400 and 'max body size' in resp.text:
        raise PayloadTooLarge(resp.text[:200])
    resp.raise_for_status()
    return resp.json()['id']


def _poll_job(job_id: str, timeout: float = 600) -> dict:
    """Poll /status/{job_id} until completed."""
    _ensure_config()
    start = time.time()
    interval = 2.0
    while time.time() - start < timeout:
        resp = requests.get(
            f'{_BASE_URL}/status/{job_id}',
            headers=_HEADERS,
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        status = data.get('status')
        if status == 'COMPLETED':
            return data['output']
        if status == 'FAILED':
            raise RuntimeError(f"Job failed: {data.get('error', 'unknown')}")
        time.sleep(min(interval, 5.0))
        interval += 0.5

    raise TimeoutError(f'Job {job_id} timed out after {timeout}s')


def submit_and_wait(
    images_b64: list[str],
    timeout: float = 600,
    max_retries: int = 3,
) -> dict:
    """Submit a batch and wait for result, with retry + exponential backoff."""
    for attempt in range(max_retries):
        try:
            job_id = _submit_async(images_b64)
            return _poll_job(job_id, timeout)
        except requests.exceptions.HTTPError as e:
            if attempt < max_retries - 1:
                wait = 2 ** attempt
                if e.response is not None and e.response.status_code == 429:
                    time.sleep(wait)
                    continue
                time.sleep(wait)
            else:
                raise
        except PayloadTooLarge:
            raise
        except Exception:
            if attempt < max_retries - 1:
                time.sleep(2 ** attempt)
            else:
                raise

    raise RuntimeError(f'Failed after {max_retries} attempts')


# ── Pod (vLLM) API ─────────────────────────────────────────────

def _pod_ocr_page(image_b64: str, timeout: float = 120) -> str:
    """Send a single page image to vLLM Pod, return markdown text."""
    url = f'{_POD_URL}/v1/chat/completions'
    logger.debug('_pod_ocr_page: POST %s (payload %d bytes)', url, len(image_b64))
    resp = requests.post(
        url,
        json={
            'model': 'chandra',
            'messages': [{'role': 'user', 'content': [
                {'type': 'image_url', 'image_url': {
                    'url': f'data:image/jpeg;base64,{image_b64}',
                }},
            ]}],
            'max_tokens': 4096,
        },
        timeout=timeout,
    )
    if resp.status_code != 200:
        logger.error('_pod_ocr_page %d: %s', resp.status_code, resp.text[:1000])
    resp.raise_for_status()
    data = resp.json()
    choices = data.get('choices', [])
    if choices:
        return choices[0].get('message', {}).get('content', '')
    return ''


def _pod_ocr_batch(images_b64: list[str], timeout: float = 120) -> list[str]:
    """OCR multiple pages via Pod. Sequential calls; vLLM handles internal batching."""
    results = []
    for img in images_b64:
        text = _pod_ocr_page(img, timeout)
        results.append(text)
    return results


def _pod_health_check() -> bool:
    """Check if vLLM Pod is responding."""
    url = f'{_POD_URL}/health'
    try:
        logger.debug('_pod_health_check: GET %s', url)
        resp = requests.get(url, timeout=10)
        logger.debug('_pod_health_check: %d', resp.status_code)
        return resp.status_code == 200
    except Exception as exc:
        logger.warning('_pod_health_check failed: %s', exc)
        return False


# ── Wrapper API ──────────────────────────────────────────────

def is_wrapper_mode() -> bool:
    """Return True if the current backend is 'wrapper'."""
    _ensure_config()
    return _BACKEND == 'wrapper'


def _wrapper_health_check() -> bool:
    """Check if wrapper server is responding."""
    url = f'{_WRAPPER_URL}/ocr'
    try:
        logger.debug('_wrapper_health_check: GET %s', url)
        resp = requests.get(url, timeout=10)
        logger.debug('_wrapper_health_check: %d', resp.status_code)
        return resp.status_code == 200
    except Exception as exc:
        logger.warning('_wrapper_health_check failed: %s', exc)
        return False


def wrapper_submit(pdf_path: str, *, force: bool = False) -> tuple[str, int, bool]:
    """Submit PDF to wrapper. Returns (job_id, total_pages, in_progress).

    Reads page count locally via pypdfium2 before submission so the caller
    can compute queue depth accurately even when the server hasn't finished
    parsing the PDF by the time we poll. Without this, large multi-page
    PDFs reported `total_pages=0` and the pipeline kept submitting more
    files to hit its queue-depth target.

    Sends our `client_id` in the form so the server can dedup repeat
    submissions of the same file by this install — and so other clients'
    GET /ocr listings can tell our jobs apart from theirs.

    The server may dedup against active jobs too (status processing/queued),
    not just completed ones. In that case it returns the existing job_id
    with `cached=true, in_progress=true` and we resume polling instead of
    queuing a duplicate. `in_progress=False` for new submits and for
    cached `done` jobs (older servers omit the field, treated as False).
    """
    _ensure_config()

    local_pages = 0
    try:
        local_pages = pdfdoc.page_count(pdf_path)
    except Exception as exc:
        logger.warning('Local page-count failed for %s: %s',
                       os.path.basename(pdf_path), exc)

    submit_url = f'{_WRAPPER_URL}/ocr'
    logger.info('Wrapper submit: POST %s (%s, %d pages local)',
                submit_url, os.path.basename(pdf_path), local_pages)
    form: dict = {'client_id': _client_id()}
    if force:
        # Tell the server to ignore any existing OCR JSON for this hash and
        # re-run OCR from scratch (used when retrying a failed PDF).
        form['force'] = 'true'
    if local_pages > 0:
        # Hint to the server — it can use this for scheduling/queue depth
        # without having to parse the PDF itself. Server should treat as
        # advisory and verify against its own parse.
        form['total_pages'] = str(local_pages)
    with open(pdf_path, 'rb') as f:
        resp = requests.post(
            submit_url,
            files={'file': f},
            data=form,
            # The wrapper answers once it has hashed, counted and stored the PDF: for one of
            # 1 GB that is tens of seconds after the last byte.
            timeout=120,
        )
    if resp.status_code != 200:
        logger.error('Wrapper submit %d: %s', resp.status_code, resp.text[:500])
    resp.raise_for_status()
    data = _wrapper_json(resp, f'submit of {os.path.basename(pdf_path)}')
    job_id = data['job_id']
    cached = bool(data.get('cached'))
    in_progress = bool(data.get('in_progress'))
    if cached:
        state = 'in-progress' if in_progress else 'completed'
        logger.info('Wrapper returned cached %s job %s for %s',
                    state, job_id, os.path.basename(pdf_path))
    # First poll to get total_pages (server may need a moment to parse PDF)
    try:
        poll = requests.get(f'{_WRAPPER_URL}/ocr/{job_id}', timeout=10).json()
        total_pages = poll.get('total_pages', 0) or 0
    except Exception:
        total_pages = 0
    # Server count wins when available (handles cached jobs); otherwise fall
    # back to the local count so queue-depth accounting isn't undercounted.
    if total_pages <= 0:
        total_pages = local_pages
    logger.info('Wrapper job_id: %s, total_pages: %d', job_id, total_pages)
    return job_id, total_pages, in_progress


def wrapper_list_jobs() -> list:
    """List all jobs known to the wrapper server (without page bodies).

    Used by the pipeline to detect server load from other users before
    submitting our first PDF. Returns [] on failure (treat as idle).
    """
    _ensure_config()
    try:
        resp = requests.get(f'{_WRAPPER_URL}/ocr', timeout=10)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []
    except Exception as exc:
        logger.warning('wrapper_list_jobs failed: %s', exc)
        return []


def wrapper_get_stats(for_this_client: bool = True) -> dict:
    """Fetch /api/stats — counts + OCR backend capacity / mode.

    Returns {} on failure. Key fields used by the client:
      - recommended_concurrency: int (mode-aware in-flight target)
      - mode: '2ocr' | 'llm+ocr' | '1ocr' | 'llm' | 'down'
      - ocr_backends_alive, ocr_backends_total

    `recommended_concurrency` is a *share*, not the machine: wrapper 0.2.4
    divides capacity between the clients using it. But the server can only
    divide by the clients it can see, and "using it" means having pages in
    flight — a client that is about to start has none, so an unqualified ask
    returns the whole server and taking it starves whoever is already there.
    Passing our `client_id` makes the server count us in and answer with our
    own share (12 → 6 when one other machine is working). Pass
    `for_this_client=False` for the server-wide view.

    Server caches probes for 5s so this is cheap to call.
    """
    _ensure_config()
    params = {}
    if for_this_client:
        params['client_id'] = _client_id()
    try:
        resp = requests.get(f'{_WRAPPER_URL}/api/stats', params=params, timeout=5)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        logger.warning('wrapper_get_stats failed: %s', exc)
        return {}


#: Used when the server is too old to answer per-client and we have to guess.
_FALLBACK_CONCURRENCY = 6


def wrapper_client_concurrency() -> int:
    """Pages this client should keep in flight — its share, not the machine's.

    Wrapper 0.2.4 splits capacity between the clients using it, and 0.2.5 says
    so in the response. Read it as the server intends:

      * `client_id` comes back as ours → it counted us, and
        `recommended_concurrency` is our share.
      * it did not (we could not identify ourselves) →
        `recommended_concurrency_new_client`, which is what a client about to
        arrive should take. `recommended_concurrency` alone would be the share
        of the clients already there, and taking that starves them.
      * neither field → a wrapper older than this contract. Split the machine
        by the clients it reports, plus us.

    The distinction is not academic: an unqualified ask on a server with one
    other client working answers 12 where our share is 6, and a batch of tens
    of thousands of pages will happily take all of it.
    """
    stats = wrapper_get_stats()
    if not stats:
        return _FALLBACK_CONCURRENCY

    if stats.get('client_id') == _client_id():
        share = int(stats.get('recommended_concurrency') or 0)
        if share:
            return share

    for_new = int(stats.get('recommended_concurrency_new_client') or 0)
    if for_new:
        return for_new

    capacity = int(stats.get('concurrency') or 0)
    if not capacity:
        return int(stats.get('recommended_concurrency') or 0) or _FALLBACK_CONCURRENCY
    return max(1, capacity // (int(stats.get('active_clients') or 0) + 1))


class WrapperReplyNotJSON(Exception):
    """The wrapper answered 2xx with something that is not JSON."""


def _wrapper_json(resp, what: str):
    """Parse a wrapper reply, saying what came back when it will not parse.

    A proxy in front of the wrapper can return an HTML page, or nothing, with a
    perfectly good status code — `raise_for_status` waves it through and
    `.json()` then fails with "Expecting value: line 1 column 1", which names
    neither the request nor the reply. That message cost a run's worth of
    guessing: it looked identical whether the server was down, the upload was
    refused, or the response was truncated.
    """
    try:
        return resp.json()
    except ValueError:
        body = (resp.text or '').strip()
        logger.error('Wrapper %s: HTTP %d, non-JSON body: %s',
                     what, resp.status_code, body[:500])
        raise WrapperReplyNotJSON(
            f'{what}: server replied HTTP {resp.status_code} with '
            f'{len(body)} bytes that are not JSON'
            + (f' — starts {body[:80]!r}' if body else ' (empty body)')
        ) from None


def wrapper_poll(job_id: str) -> dict:
    """Poll a wrapper job. Returns the full job dict."""
    _ensure_config()
    resp = requests.get(f'{_WRAPPER_URL}/ocr/{job_id}', timeout=30)
    resp.raise_for_status()
    return _wrapper_json(resp, f'poll of job {job_id}')


#: What the wrapper says about how a page was read, kept beside its text when it is there:
#: `truncated` (0.3.30 on) is True when the model stopped at its limit — the page is 'ok'
#: all the same, and its end is missing — and None when nobody looked; `temperature` goes
#: with it. `backend` and `model` (0.3.31 on) are which Chandra read it: the pages of one
#: document can come from several. A page without a field was collected before it was kept.
PAGE_READ_FIELDS = ('truncated', 'temperature', 'backend', 'model')


def wrapper_collect(job: dict) -> tuple[dict, int]:
    """Parse completed job into (raw_pages, total_pages)."""
    total_pages = job.get('total_pages', 0)
    raw_pages = {}
    for page in job.get('pages', []):
        if page is None:
            continue
        if page.get('status') == 'ok':
            page_idx = page['page']
            raw_pages[page_idx] = {
                'page': page_idx,
                'markdown': page.get('markdown', ''),
                **{k: page[k] for k in PAGE_READ_FIELDS if k in page},
            }
            if page.get('truncated'):
                logger.warning('Wrapper page %d stopped at the limit: its end is missing', page_idx)
        else:
            logger.warning('Wrapper page %d failed: %s', page.get('page', -1),
                           page.get('error', 'unknown'))
    logger.info('Wrapper done: %d/%d pages OK', len(raw_pages), total_pages)
    return raw_pages, total_pages


def _wrapper_ocr_pdf(pdf_path: str, timeout: float = 600, poll_interval: float = 5.0,
                     progress_callback=None, force: bool = False) -> tuple[dict, int]:
    """Submit PDF to wrapper, poll until done, return (raw_pages, total_pages).

    Single-file convenience wrapper around submit/poll/collect.
    """
    job_id, total_pages, _in_progress = wrapper_submit(pdf_path, force=force)

    # Poll until server reports a terminal status.
    poll_errors = 0
    while True:
        try:
            job = wrapper_poll(job_id)
            poll_errors = 0
        except Exception as exc:
            poll_errors += 1
            logger.warning('Wrapper poll error (%d): %s', poll_errors, exc)
            if poll_errors >= 10:
                raise RuntimeError(f'Wrapper poll failed {poll_errors} times: {exc}') from exc
            time.sleep(poll_interval)
            continue

        status = job['status']
        done_pages = job.get('done_pages', 0)
        total_pages = job.get('total_pages', total_pages)
        logger.debug('Wrapper poll: %s (%d/%d pages)', status, done_pages, total_pages)

        if progress_callback and total_pages > 0:
            progress_callback(done_pages, total_pages,
                              f'OCR {done_pages}/{total_pages} pages ({status})')

        if status in ('done', 'done_with_errors'):
            break
        if status == 'failed':
            raise RuntimeError(f'Wrapper job failed: {job_id}')
        time.sleep(poll_interval)

    return wrapper_collect(job)


# ── High-level OCR ───────────────────────────────────────────

def ocr_pdf(
    pdf_path: str,
    dpi: int = 150,
    batch_size: int = 6,
    timeout: float = 600,
    max_retries: int = 3,
    progress_callback=None,
    force: bool = False,
) -> list[dict]:
    """OCR an entire PDF via RunPod.

    Returns list of {'page': int (1-based), 'text': str} sorted by page.

    progress_callback(current_batch, total_batches, msg) is called per batch.
    """
    _ensure_config()

    if _BACKEND == 'wrapper':
        raw_pages, total_pages = _wrapper_ocr_pdf(pdf_path, timeout=timeout,
                                                  progress_callback=progress_callback,
                                                  force=force)
        results = []
        for idx in sorted(raw_pages.keys()):
            text = (raw_pages[idx].get('markdown') or '').strip()
            if text:
                results.append({'page': idx + 1, 'text': text})
        raw_result = {
            'pdf': os.path.basename(pdf_path),
            'processed_at': datetime.now().isoformat(),
            'total_pages': total_pages,
            'done_pages': len(raw_pages),
            'pages': sorted(raw_pages.values(), key=lambda p: p['page']),
        }
        return results, raw_result

    total_pages = pdfdoc.page_count(pdf_path)

    all_page_indices = list(range(total_pages))
    raw_pages = {}  # page_idx -> raw page_data

    if _BACKEND == 'pod':
        # Pod mode: sequential vLLM calls (no polling, no worker wake-up)
        if not _pod_health_check():
            raise RuntimeError('OCR Pod is not responding. Check ocr_pod_url.')

        batches = [
            all_page_indices[i:i + batch_size]
            for i in range(0, len(all_page_indices), batch_size)
        ]
        for batch_num, chunk_indices in enumerate(batches):
            if progress_callback:
                progress_callback(
                    batch_num + 1,
                    len(batches),
                    f'OCR batch {batch_num + 1}/{len(batches)} '
                    f'(pages {chunk_indices[0] + 1}-{chunk_indices[-1] + 1})',
                )
            images_b64 = render_pages(pdf_path, chunk_indices, dpi)
            texts = _pod_ocr_batch(images_b64, timeout)
            for text, page_idx in zip(texts, chunk_indices, strict=False):
                raw_pages[page_idx] = {
                    'page': page_idx,
                    'markdown': text,
                }
    else:
        # Serverless mode: async submit + poll
        ensure_workers_ready()

        batches = [
            all_page_indices[i:i + batch_size]
            for i in range(0, len(all_page_indices), batch_size)
        ]
        for batch_num, chunk_indices in enumerate(batches):
            if progress_callback:
                progress_callback(
                    batch_num + 1,
                    len(batches),
                    f'OCR batch {batch_num + 1}/{len(batches)} '
                    f'(pages {chunk_indices[0] + 1}-{chunk_indices[-1] + 1})',
                )
            images_b64 = render_pages(pdf_path, chunk_indices, dpi)

            try:
                output = submit_and_wait(images_b64, timeout, max_retries)
            except PayloadTooLarge:
                half = len(images_b64) // 2
                if half < 1:
                    continue
                for sub_start in range(0, len(images_b64), half):
                    sub_imgs = images_b64[sub_start:sub_start + half]
                    sub_indices = chunk_indices[sub_start:sub_start + half]
                    try:
                        sub_output = submit_and_wait(sub_imgs, timeout, max_retries)
                        for page_data, page_idx in zip(
                            sub_output.get('pages', []), sub_indices, strict=False
                        ):
                            page_data['page'] = page_idx
                            raw_pages[page_idx] = page_data
                    except Exception:
                        pass
                continue

            for page_data, page_idx in zip(output.get('pages', []), chunk_indices, strict=False):
                page_data['page'] = page_idx
                raw_pages[page_idx] = page_data

    # Build results: text-only list + full raw data
    # Chandra2-vllm returns 'markdown' (full page text) and 'chunks' (structured blocks)
    results = []
    for idx in sorted(raw_pages.keys()):
        text = (
            raw_pages[idx].get('markdown')
            or raw_pages[idx].get('text')
            or ''
        ).strip()
        if text:
            results.append({'page': idx + 1, 'text': text})

    raw_result = {
        'pdf': os.path.basename(pdf_path),
        'processed_at': datetime.now().isoformat(),
        'total_pages': total_pages,
        'done_pages': len(raw_pages),
        'pages': sorted(raw_pages.values(), key=lambda p: p['page']),
    }

    return results, raw_result
