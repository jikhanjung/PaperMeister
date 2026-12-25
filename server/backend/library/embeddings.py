"""The embedding service: text → vectors (devlog 20261225_P01).

An OpenAI-style `POST <PMSERVER_EMBED_URL>/v1/embeddings` (vLLM on ocrserver, GPU 1), asked
for `PMSERVER_EMBED_DIM` dimensions. Vectors come back L2-normalised here whatever the server
did, so a dot product is the cosine. A question gets Qwen3-Embedding's instruction in front;
passages go as they are.

Errors say what to do next: `Busy` (429/503, wait `retry_after`), `Down` (unreachable or
another 5xx: wait), `Wrong` (an answer that cannot be used: count it).
"""
import math

import requests
from django.conf import settings


class EmbedError(Exception):
    pass


class Busy(EmbedError):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class Down(EmbedError):
    pass


class Wrong(EmbedError):
    pass


def configured() -> bool:
    return bool(settings.PMSERVER_EMBED_URL and settings.PMSERVER_EMBED_MODEL)


def model_tag() -> str:
    """What a stored vector says it was made with: a different tag means embedding it again."""
    return f'{settings.PMSERVER_EMBED_MODEL}@{settings.PMSERVER_EMBED_DIM}'


def query_text(question: str) -> str:
    instruction = settings.PMSERVER_EMBED_QUERY_INSTRUCTION
    return f'Instruct: {instruction}\nQuery:{question}' if instruction else question


def _post(url: str, body: dict, timeout: float):
    return requests.post(url, json=body, timeout=timeout)


def _retry_after(resp) -> float | None:
    try:
        return float(resp.headers.get('Retry-After'))
    except (TypeError, ValueError):
        return None


def normalise(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if not norm or not math.isfinite(norm):
        raise Wrong('a zero or non-finite vector')
    return [x / norm for x in vec]


def embed(texts: list[str], *, query: bool = False, timeout: float = 120.0) -> list[list[float]]:
    """One vector a text, in order."""
    if not texts:
        return []
    if not configured():
        raise Down('embedding is not configured')
    inputs = [query_text(t) for t in texts] if query else list(texts)
    body = {'model': settings.PMSERVER_EMBED_MODEL, 'input': inputs,
            'dimensions': settings.PMSERVER_EMBED_DIM, 'encoding_format': 'float'}
    try:
        resp = _post(settings.PMSERVER_EMBED_URL + '/v1/embeddings', body, timeout)
    except requests.RequestException as exc:
        raise Down(f'embed: {exc}') from exc
    if resp.status_code in (429, 503):
        raise Busy(f'embed: {resp.status_code}', _retry_after(resp))
    if resp.status_code >= 500:
        raise Down(f'embed: {resp.status_code} {resp.text[:200]}')
    if resp.status_code != 200:
        raise Wrong(f'embed: {resp.status_code} {resp.text[:300]}')
    try:
        data = sorted(resp.json()['data'], key=lambda d: d.get('index', 0))
        vectors = [[float(x) for x in d['embedding']] for d in data]
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Wrong(f'embed: an answer without vectors ({exc})') from exc
    if len(vectors) != len(texts):
        raise Wrong(f'embed: {len(vectors)} vectors for {len(texts)} texts')
    dim = settings.PMSERVER_EMBED_DIM
    if any(len(v) != dim for v in vectors):
        raise Wrong(f'embed: vectors of {len(vectors[0])} dimensions, not {dim}')
    return [normalise(v) for v in vectors]
