"""The library wiki on disk (devlog 20261210_P02): markdown pages in a git repository.

    <data>/wiki/
      AGENTS.md          the schema — people edit it; the model never writes it
      index.md           made from the pages (rebuild_index)
      log.md             one line per ingest or chat turn, appended
      papers/<key>.md    one a document
      taxa/ formations/ localities/ topics/   one an entity, named as written ("Redlichia nobilis")

Every write goes through `write_page` (a path inside the wiki, in a known directory, never
AGENTS.md) and a batch of writes ends in one commit (`commit`), so a page's history is its
git log. One writer at a time: `lock()` (an OS file lock) around an ingest or a chat turn.
"""
from __future__ import annotations

import contextlib
import fcntl
import re
import shutil
import subprocess
from pathlib import Path

from django.conf import settings

SCHEMA_FILE = 'AGENTS.md'
INDEX = 'index'
LOG = 'log'
#: Directory of each kind of page.
DIRS = {'paper': 'papers', 'taxon': 'taxa', 'formation': 'formations', 'locality': 'localities', 'topic': 'topics'}
KIND_OF_DIR = {v: k for k, v in DIRS.items()}
#: A wiki link: [[taxa/Redlichia nobilis]] or [[papers/kim-2021-ab12cd34|Kim 2021]] (a #section is kept).
LINK = re.compile(r'\[\[([^\]\|#\n]+)(#[^\]\|\n]*)?(?:\|([^\]\n]+))?\]\]')
_BAD = re.compile(r'[\\/:#|\[\]^*?"<>\x00-\x1f]')
_FRONT = re.compile(r'\A---\n(.*?)\n---\n', re.S)


class WikiError(Exception):
    """A write the wiki refuses (a bad path, the schema file, …); the message says why."""


def root() -> Path:
    return Path(settings.PMSERVER_WIKI_DIR)


def _git(*args: str, check: bool = True) -> str:
    out = subprocess.run(['git', '-C', str(root()), '-c', 'user.name=PaperMeister', '-c',
                          'user.email=pmserver@localhost', '-c', 'core.quotepath=off', *args],
                         capture_output=True, text=True)
    if check and out.returncode != 0:
        raise WikiError(f'git {args[0]}: {out.stderr.strip()[:300]}')
    return out.stdout


def ensure() -> Path:
    """The wiki directory, a git repository with the schema in it, made on first use."""
    r = root()
    r.mkdir(parents=True, exist_ok=True)
    if not (r / '.git').exists():
        _git('init', '-q', '-b', 'main')
    if not (r / SCHEMA_FILE).exists():
        shutil.copy(Path(__file__).parent / 'schema' / SCHEMA_FILE, r / SCHEMA_FILE)
        for name in (INDEX, LOG):
            if not (r / f'{name}.md').exists():
                (r / f'{name}.md').write_text(f'# {"Index" if name == INDEX else "Log"}\n', encoding='utf-8')
        commit('wiki: start', author='PaperMeister')
    return r


def tidy() -> None:
    """Drop what a writer killed mid-way left uncommitted (a restart during an ingest).
    Under the lock only: every finished change is committed at once, so anything else is debris."""
    if _git('status', '--porcelain', check=False).strip():
        _git('reset', '-q', '--hard', 'HEAD', check=False)
        _git('clean', '-q', '-fd', check=False)


@contextlib.contextmanager
def lock():
    """One writer at a time (an ingest, a chat turn), across processes."""
    path = root().parent / f'{root().name}.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a') as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            if (root() / '.git').exists():
                tidy()
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


# ── names ──────────────────────────────────────────────────────────────────

def clean_name(name: str) -> str:
    """A page name as a file name: no path characters, single spaces, at most 120 characters."""
    name = ' '.join(_BAD.sub(' ', name or '').split()).strip(' .')
    return name[:120].rstrip(' .')


def normal(page: str) -> str:
    """`taxa/Redlichia nobilis` from what a link or a tool gave ('taxa/Redlichia nobilis.md', '/taxa/…')."""
    page = (page or '').strip().strip('/')
    if page.endswith('.md'):
        page = page[:-3]
    if page in (INDEX, LOG, SCHEMA_FILE[:-3]):
        return page
    head, _sep, tail = page.partition('/')
    if head not in KIND_OF_DIR or not tail or '/' in tail:
        raise WikiError(f'not a wiki page: {page!r} (one of {", ".join(sorted(KIND_OF_DIR))}/<name>, index, log)')
    name = clean_name(tail)
    if not name:
        raise WikiError(f'not a page name: {tail!r}')
    return f'{head}/{name}'


def path_of(page: str) -> Path:
    p = (root() / f'{normal(page)}.md').resolve()
    if root().resolve() not in p.parents:
        raise WikiError('outside the wiki')
    return p


def kind_of(page: str) -> str:
    head = normal(page).partition('/')[0]
    return KIND_OF_DIR.get(head, head)


# ── pages ──────────────────────────────────────────────────────────────────

def exists(page: str) -> bool:
    try:
        return path_of(page).exists()
    except WikiError:
        return False


def read(page: str) -> str:
    p = path_of(page)
    if not p.exists():
        raise WikiError(f'no page {normal(page)!r}')
    return p.read_text(encoding='utf-8')


def write_page(page: str, text: str) -> str:
    """Write a page (made if new). The schema file is the people's: refused."""
    page = normal(page)
    if page == SCHEMA_FILE[:-3]:
        raise WikiError('AGENTS.md (the schema) is edited by people only')
    p = path_of(page)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text.rstrip() + '\n', encoding='utf-8')
    return page


def delete_page(page: str) -> None:
    page = normal(page)
    if page in (INDEX, LOG, SCHEMA_FILE[:-3]):
        raise WikiError(f'{page} cannot be deleted')
    p = path_of(page)
    if not p.exists():
        raise WikiError(f'no page {page!r}')
    p.unlink()


def pages(kind: str | None = None) -> list[str]:
    """Every page (`taxa/Redlichia nobilis`), or those of one kind, sorted."""
    r = root()
    dirs = [DIRS[kind]] if kind else list(DIRS.values())
    out = []
    for d in dirs:
        if (r / d).is_dir():
            out += [f'{d}/{p.stem}' for p in (r / d).glob('*.md')]
    return sorted(out, key=str.casefold)


def front_matter(text: str) -> tuple[dict, str]:
    """The `---` block at the top as a flat dict (key: value lines), and the rest."""
    m = _FRONT.match(text)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(':')
        if sep:
            meta[k.strip()] = v.strip()
    return meta, text[m.end():]


def links(text: str) -> list[str]:
    out = []
    for m in LINK.finditer(text):
        try:
            out.append(normal(m.group(1)))
        except WikiError:
            out.append(m.group(1).strip())
    return out


def backlinks(page: str) -> list[str]:
    """Pages that link to this one."""
    page = normal(page)
    return [p for p in pages() + [INDEX] if p != page and page in links(read(p))]


def section(text: str, heading: str) -> tuple[int, int] | None:
    """The span of a `## heading` section's body (to the next `## ` or the end)."""
    m = re.search(rf'^## {re.escape(heading)}[ \t]*\n', text, re.M)
    if not m:
        return None
    nxt = re.search(r'^## ', text[m.end():], re.M)
    return m.end(), m.end() + nxt.start() if nxt else len(text)


def set_section(text: str, heading: str, body: str, before: str | None = None) -> str:
    """Replace a `## heading` section's body, or add the section (before `## before`, else at the end)."""
    body = body.strip('\n') + '\n\n'
    span = section(text, heading)
    if span:
        return text[:span[0]] + body + text[span[1]:]
    block = f'## {heading}\n{body}'
    at = section(text, before) if before else None
    if at:
        head = text.rfind(f'## {before}', 0, at[0])
        return text[:head] + block + text[head:]
    return text.rstrip('\n') + '\n\n' + block


# ── git ────────────────────────────────────────────────────────────────────

def commit(message: str, author: str = 'PaperMeister') -> str:
    """Commit everything changed; the new commit's id, or '' when nothing changed."""
    _git('add', '-A')
    if not _git('status', '--porcelain'):
        return ''
    _git('commit', '-q', '-m', message, '--author', f'{author} <{author}@pmserver>')
    return _git('rev-parse', 'HEAD').strip()


def history(page: str | None = None, n: int = 30) -> list[dict]:
    args = ['log', f'-{n}', '--format=%H%x1f%an%x1f%aI%x1f%s']
    if page:
        args += ['--', f'{normal(page)}.md']
    out = []
    for line in _git(*args, check=False).splitlines():
        h, a, when, subject = (line.split('\x1f') + ['', '', '', ''])[:4]
        out.append({'id': h, 'author': a, 'when': when, 'subject': subject})
    return out


def commit_info(commit_id: str) -> dict | None:
    if not re.fullmatch(r'[0-9a-f]{7,40}', commit_id or ''):
        return None
    line = _git('show', '-s', '--format=%H%x1f%an%x1f%aI%x1f%s', commit_id, check=False).strip()
    if not line:
        return None
    h, a, when, subject = (line.split('\x1f') + ['', '', '', ''])[:4]
    return {'id': h, 'author': a, 'when': when, 'subject': subject}


def diff(commit_id: str, page: str | None = None) -> str:
    if not re.fullmatch(r'[0-9a-f]{7,40}', commit_id or ''):
        raise WikiError('not a commit id')
    args = ['show', '--format=', '--no-color', commit_id]
    if page:
        args += ['--', f'{normal(page)}.md']
    return _git(*args, check=False)


def file_at(rev: str, page: str) -> str | None:
    """A page as it was at a commit (`abc123`, `abc123^`); None if it did not exist."""
    out = subprocess.run(['git', '-C', str(root()), 'show', f'{rev}:{normal(page)}.md'], capture_output=True)
    return out.stdout.decode('utf-8') if out.returncode == 0 else None


def changed_pages(commit_id: str) -> list[str]:
    out = _git('show', '--name-only', '--no-renames', '--format=', commit_id, check=False)
    return [p[:-3] for p in out.splitlines() if p.endswith('.md')]


def revert(commit_id: str, author: str) -> str:
    """Undo one commit with a new commit; refuses when later commits changed the same lines."""
    if not re.fullmatch(r'[0-9a-f]{7,40}', commit_id or ''):
        raise WikiError('not a commit id')
    out = subprocess.run(['git', '-C', str(root()), '-c', 'user.name=PaperMeister', '-c',
                          'user.email=pmserver@localhost', 'revert', '--no-edit', commit_id],
                         capture_output=True, text=True)
    if out.returncode != 0:
        _git('revert', '--abort', check=False)
        raise WikiError('later changes touch the same lines; it cannot be undone automatically')
    _git('commit', '--amend', '-q', '--no-edit', '--author', f'{author} <{author}@pmserver>')
    return _git('rev-parse', 'HEAD').strip()
