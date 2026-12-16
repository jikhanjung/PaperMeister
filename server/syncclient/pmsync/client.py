"""The server's API v1, as PaperMeister Sync uses it."""
import gzip
import json
from pathlib import Path

import requests

from . import PARTIAL_PROTOCOL, PROTOCOL, __version__


class ServerError(RuntimeError):
    def __init__(self, status: int, body):
        self.status, self.body = status, body
        detail = (body.get('detail') or '') if isinstance(body, dict) else str(body)[:300]
        code = (body.get('error') or '') if isinstance(body, dict) else ''
        super().__init__(f'{status}{" " + code if code else ""}: {detail}')

    @property
    def code(self) -> str:
        return self.body.get('error', '') if isinstance(self.body, dict) else ''


class Server:
    def __init__(self, base_url: str, user_id: str, *, session: requests.Session | None = None,
                 timeout: float = 60):
        self.base = base_url.rstrip('/') + '/api/v1'
        self.http = session or requests.Session()
        self.http.headers.update({'X-PM-User': user_id, 'User-Agent': f'PaperMeisterSync/{__version__}'})
        self.timeout = timeout

    def _check(self, resp: requests.Response):
        try:
            body = resp.json()
        except ValueError:
            body = resp.text
        if resp.status_code >= 400:
            raise ServerError(resp.status_code, body)
        return body

    def me(self) -> dict:
        return self._check(self.http.get(f'{self.base}/me', timeout=self.timeout))

    def sources(self) -> list[dict]:
        return self._check(self.http.get(f'{self.base}/sources', timeout=self.timeout))

    def register_source(self, kind: str, name: str, external_id: str) -> dict:
        return self._check(self.http.post(f'{self.base}/sources', timeout=self.timeout,
                                          json={'kind': kind, 'name': name, 'external_id': external_id}))

    def source_status(self, source_id: int) -> dict:
        return self._check(self.http.get(f'{self.base}/sources/{source_id}/status', timeout=self.timeout))

    def snapshot(self, source_id: int, snap: dict) -> dict:
        body = gzip.compress(json.dumps(snap, ensure_ascii=False).encode('utf-8'))
        return self._check(self.http.put(
            f'{self.base}/sources/{source_id}/snapshot', data=body, timeout=max(self.timeout, 600),
            headers={'Content-Type': 'application/json', 'Content-Encoding': 'gzip',
                     'X-PMSync-Version': str(PARTIAL_PROTOCOL if snap.get('partial') else PROTOCOL)}))

    #: The server answers at most this many hashes (both lists together) per lookup.
    LOOKUP_BATCH = 5000

    def lookup(self, sha256: list[str] = (), md5: list[str] = ()) -> dict:
        """Which of these the server has: {'sha256': [...], 'md5': {md5: sha256}}.
        Asked in batches — a whole library is more than one request may carry."""
        wanted = [('sha256', h) for h in sha256] + [('md5', h) for h in md5]
        have: dict = {'sha256': [], 'md5': {}}
        for start in range(0, len(wanted), self.LOOKUP_BATCH) if wanted else [0]:
            chunk = wanted[start:start + self.LOOKUP_BATCH]
            got = self._check(self.http.post(f'{self.base}/blobs/lookup', timeout=self.timeout, json={
                'sha256': [h for kind, h in chunk if kind == 'sha256'],
                'md5': [h for kind, h in chunk if kind == 'md5']}))
            have['sha256'] += got.get('sha256') or []
            have['md5'].update(got.get('md5') or {})
        return have

    def put_blob(self, sha256: str, path: Path) -> dict:
        """Stream the file; a multi-hundred-MB volume never sits in memory."""
        with open(path, 'rb') as f:
            return self._check(self.http.put(f'{self.base}/blobs/{sha256}', data=f, timeout=max(self.timeout, 1800),
                                             headers={'Content-Type': 'application/pdf'}))

    # ── this program's own update (server 0.30+) ─────────────────────────────

    def sync_client(self) -> dict:
        return self._check(self.http.get(f'{self.base}/sync-client', timeout=self.timeout))

    def get_installer(self, version: str) -> requests.Response:
        """The installer as a streamed response; the caller reads and closes it."""
        resp = self.http.get(f'{self.base}/sync-client/{version}/installer', timeout=self.timeout, stream=True)
        if resp.status_code >= 400:
            self._check(resp)
        return resp

    # ── a desktop's processing results (devlog 139) ─────────────────────────

    def results_wanted(self, sha256: list[str]) -> dict[str, list[str]]:
        """sha256 → the stages (ocr, info, refs, figs) the server would take a desktop's
        results for. A server before 0.24 has no such call: ServerError 404."""
        wanted: dict[str, list[str]] = {}
        for start in range(0, len(sha256), self.LOOKUP_BATCH):
            got = self._check(self.http.post(f'{self.base}/results/wanted', timeout=self.timeout,
                                             json={'sha256': list(sha256[start:start + self.LOOKUP_BATCH])}))
            wanted.update(got.get('wanted') or {})
        return wanted

    def put_results(self, sha256: str, results: dict) -> dict:
        """One document's results; the answer says per stage 'saved', 'kept' or 'rejected: …'."""
        body = gzip.compress(json.dumps(results, ensure_ascii=False).encode('utf-8'))
        return self._check(self.http.put(
            f'{self.base}/documents/{sha256}/results', data=body, timeout=max(self.timeout, 300),
            headers={'Content-Type': 'application/json', 'Content-Encoding': 'gzip'}))
