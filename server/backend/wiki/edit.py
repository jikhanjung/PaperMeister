"""Changing the wiki from the wiki chat (devlog 20261210_P02): write, edit, move, merge and
delete pages, each a commit by the person whose turn it is, and undoing a whole turn.

The model calls these through the assistant's tools (assistant.tools, only on a wiki
chat turn). Every change is checked here — the kind of page, its front matter, that the
papers it cites have pages — and committed at once under the wiki lock, so nothing is
ever left uncommitted for an ingest to sweep up. A turn's commits are kept on the turn;
`undo_turn` puts each page it touched back as it was, unless someone changed it since.
"""
from __future__ import annotations

import re

from . import store
from .ingest import append_log, rebuild_index

MAX_PAGE = 120_000
PAPER_CITE = re.compile(r'\[\[papers/([^\]\|#\n]+)')


class EditError(store.WikiError):
    pass


def _check(page: str, text: str, old: str | None) -> list[str]:
    """Refuse what breaks the schema; the warnings worth telling the model."""
    if len(text) > MAX_PAGE:
        raise EditError(f'page too long ({len(text)} characters; at most {MAX_PAGE})')
    if page in (store.INDEX, store.LOG):
        raise EditError(f'{page} is kept by the server')
    kind = store.kind_of(page)
    meta, body = store.front_matter(text)
    if meta.get('type') != kind:
        raise EditError(f'a {page.split("/")[0]}/ page starts with a front matter block whose type is '
                        f'"{kind}": ---\\ntype: {kind}\\n…\\n---')
    if not re.search(r'^# \S', body, re.M):
        raise EditError('a page needs a "# Title" line after the front matter')
    if kind == 'paper':
        if old is None:
            raise EditError('paper pages are made by the server when a paper is ingested')
        if store.front_matter(old)[0].get('sha256') != meta.get('sha256'):
            raise EditError("a paper page's sha256 cannot change")
    missing_papers = sorted({k for k in PAPER_CITE.findall(text) if not store.exists(f'papers/{k}')})
    if missing_papers:
        raise EditError('cites papers that have no wiki page (cite only papers/ pages that exist): '
                        + ', '.join(missing_papers[:10]))
    warnings = []
    absent = sorted({p for p in store.links(text) if not p.startswith('papers/') and not store.exists(p)} - {page})
    if absent:
        warnings.append('links to pages not written yet: ' + ', '.join(absent[:10]))
    return warnings


def _commit(turn, user: str, what: str) -> str:
    rebuild_index()
    commit = store.commit(f'chat #{turn.pk}: {what}' if turn else f'edit: {what}', author=user)
    if turn is not None and commit:
        turn.wiki_commits = [*turn.wiki_commits, commit]
        type(turn).objects.filter(pk=turn.pk).update(wiki_commits=turn.wiki_commits)
    return commit


def write(page: str, text: str, *, user: str, turn=None) -> dict:
    with store.lock():
        store.ensure()
        page = store.normal(page)
        old = store.read(page) if store.exists(page) else None
        warnings = _check(page, text, old)
        if old is not None and old.rstrip() == text.rstrip():
            return {'page': page, 'changed': False}
        store.write_page(page, text)
        commit = _commit(turn, user, f'{"write" if old is not None else "new"} {page}')
    return {'page': page, 'changed': True, 'created': old is None, 'commit': commit, 'warnings': warnings}


def edit(page: str, old_text: str, new_text: str, *, user: str, turn=None) -> dict:
    """Replace one exact passage of a page."""
    with store.lock():
        store.ensure()
        page = store.normal(page)
        text = store.read(page)
        n = text.count(old_text) if old_text else 0
        if n != 1:
            raise EditError(f'old_text is found {n} times in {page}; give a passage that occurs exactly once')
        new = text.replace(old_text, new_text)
        warnings = _check(page, new, text)
        store.write_page(page, new)
        commit = _commit(turn, user, f'edit {page}')
    return {'page': page, 'changed': True, 'commit': commit, 'warnings': warnings}


def _relink(old: str, new: str) -> list[str]:
    """Point every link to `old` at `new`; the pages changed."""
    pat = re.compile(r'\[\[' + re.escape(old) + r'(?=[\]\|#])')
    changed = []
    for p in store.pages():
        text = store.read(p)
        fixed = pat.sub('[[' + new, text)
        if fixed != text:
            store.write_page(p, fixed)
            changed.append(p)
    return changed


def _rename_inside(text: str, old_name: str, new_name: str, kind: str) -> str:
    text = re.sub(r'^type:.*$', f'type: {kind}', text, count=1, flags=re.M)
    text = re.sub(r'^name:.*$', f'name: {new_name}', text, count=1, flags=re.M)
    return re.sub(rf'^# {re.escape(old_name)}\s*$', f'# {new_name}', text, count=1, flags=re.M)


def move(page: str, to: str, *, user: str, turn=None) -> dict:
    """Rename a page (or make it another kind), and the links to it."""
    with store.lock():
        store.ensure()
        page, to = store.normal(page), store.normal(to)
        if 'paper' in (store.kind_of(page), store.kind_of(to)) or page in (store.INDEX, store.LOG):
            raise EditError('only taxon, formation, locality and topic pages move')
        if store.exists(to):
            raise EditError(f'{to} exists; merge into it instead')
        text = _rename_inside(store.read(page), page.split('/', 1)[1], to.split('/', 1)[1], store.kind_of(to))
        store.write_page(to, text)
        store.delete_page(page)
        relinked = _relink(page, to)
        commit = _commit(turn, user, f'move {page} → {to}')
    return {'page': to, 'from': page, 'links_fixed_in': relinked, 'commit': commit}


def merge(page: str, into: str, *, user: str, turn=None) -> dict:
    """Fold one page into another (a synonym, a duplicate): its Literature bullets and names
    go to `into`, links follow, and the page goes. `into`'s overview is left to rewrite."""
    with store.lock():
        store.ensure()
        page, into = store.normal(page), store.normal(into)
        if page == into or 'paper' in (store.kind_of(page), store.kind_of(into)):
            raise EditError('merge two different taxon, formation, locality or topic pages')
        src, dst = store.read(page), store.read(into)
        span = store.section(src, 'Literature')
        bullets = [b for b in (src[span[0]:span[1]] if span else '').splitlines() if b.startswith('- ')]
        tspan = store.section(dst, 'Literature')
        have = [b for b in (dst[tspan[0]:tspan[1]] if tspan else '').splitlines() if b.strip()]
        dst = store.set_section(dst, 'Literature', '\n'.join(dict.fromkeys(have + bullets)))
        meta_src, _ = store.front_matter(src)
        meta_dst, _ = store.front_matter(dst)
        names = [a.strip() for a in (meta_dst.get('aliases') or '').strip('[]').split(',') if a.strip()]
        names += [page.split('/', 1)[1]] + [a.strip() for a in (meta_src.get('aliases') or '').strip('[]').split(',')
                                            if a.strip()]
        names = [n for n in dict.fromkeys(names) if n != into.split('/', 1)[1]]
        if re.search(r'^aliases:', dst, re.M):
            dst = re.sub(r'^aliases:.*$', f'aliases: [{", ".join(names)}]', dst, count=1, flags=re.M)
        store.write_page(into, dst)
        store.delete_page(page)
        relinked = _relink(page, into)
        commit = _commit(turn, user, f'merge {page} → {into}')
    return {'page': into, 'merged': page, 'bullets_moved': len(bullets), 'links_fixed_in': relinked,
            'commit': commit, 'note': f'rewrite the Overview of {into} to take in what came from {page}'}


def delete(page: str, *, user: str, turn=None, force: bool = False) -> dict:
    with store.lock():
        store.ensure()
        page = store.normal(page)
        if store.kind_of(page) == 'paper':
            raise EditError('paper pages go when their paper leaves the wiki, not by hand')
        linked = store.backlinks(page)
        linked = [p for p in linked if p != store.INDEX]
        if linked and not force:
            raise EditError(f'{len(linked)} pages link here ({", ".join(linked[:8])}); move or merge it, '
                            'or delete with force=true to leave those links unwritten')
        store.delete_page(page)
        commit = _commit(turn, user, f'delete {page}')
    return {'deleted': page, 'links_left': linked, 'commit': commit}


def finish_turn(turn, user: str, question: str) -> str:
    """The log line of a turn that changed the wiki."""
    if not turn.wiki_commits:
        return ''
    with store.lock():
        append_log('chat', user, f'#{turn.pk} {" ".join(question.split())[:120]}')
        return store.commit(f'chat #{turn.pk}: log', author=user)


def undo_turn(turn, user: str) -> dict:
    """Put each page the turn changed back as it was before it — refused, page by page,
    where someone changed it since (said in `kept`)."""
    commits = list(turn.wiki_commits)
    if not commits:
        raise EditError('this turn changed nothing')
    with store.lock():
        store.ensure()
        pages: dict[str, tuple[str, str]] = {}          # page → (first commit, last commit) touching it
        for c in commits:
            for p in store.changed_pages(c):
                if p in (store.INDEX, store.LOG, 'AGENTS'):
                    continue
                pages[p] = (pages[p][0], c) if p in pages else (c, c)
        restored, kept = [], []
        for p, (first, last) in pages.items():
            after = store.file_at(last, p)
            now = store.path_of(p).read_text(encoding='utf-8') if store.exists(p) else None
            if now != after:
                kept.append(p)
                continue
            before = store.file_at(f'{first}^', p)
            if before == now:              # made and gone again within the turn
                continue
            if before is None:
                store.delete_page(p)
            else:
                store.write_page(p, before)
            restored.append(p)
        if not restored:
            raise EditError('every page it changed was changed again since; nothing undone')
        rebuild_index()
        append_log('undo', user, f'chat #{turn.pk}')
        commit = store.commit(f'undo chat #{turn.pk}', author=user)
    type(turn).objects.filter(pk=turn.pk).update(reverted_by=commit)
    return {'commit': commit, 'restored': restored, 'kept': kept}
