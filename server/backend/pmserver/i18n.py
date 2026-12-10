"""The web's translations without GNU gettext (the build host and the image have none).

English is the source language: templates use `{% translate "…" %}` and
`{% blocktranslate trimmed %}…{% endblocktranslate %}`, Python `gettext`/`_`. Korean
lives in locale/ko/LC_MESSAGES/django.po, kept by hand, and the compiled .mo beside it
is committed.

    python -m pmserver.i18n check     # every string has a Korean translation; the .mo is current
    python -m pmserver.i18n compile   # django.po → django.mo
    python -m pmserver.i18n missing   # the untranslated strings, as .po entries to fill in

tests/test_i18n.py runs `check`, so a string added without its translation fails CI.
"""
from __future__ import annotations

import ast
import re
import struct
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
PO = BACKEND / 'locale' / 'ko' / 'LC_MESSAGES' / 'django.po'
MO = PO.with_suffix('.mo')
SOURCES = ('library', 'assistant', 'pipeline', 'pmserver', 'wiki')
GETTEXT = {'_', 'gettext', 'gettext_lazy', 'gettext_noop'}

TRANSLATE = re.compile(r"""\{%\s*(?:translate|trans)\s+(["'])(.*?)\1(?:\s+(?:as\s+\w+|noop))*\s*%\}""", re.S)
BLOCK = re.compile(r'\{%\s*blocktranslate\b([^%]*)%\}(.*?)\{%\s*endblocktranslate\s*%\}', re.S)
VAR = re.compile(r'\{\{\s*(\w+)\s*\}\}')


def _block_msgid(opts: str, body: str) -> str:
    """Django's msgid for a blocktranslate: {{ x }} → %(x)s, % doubled, `trimmed` folds lines."""
    if 'trimmed' not in opts.split():
        raise ValueError('use {% blocktranslate trimmed %} (the checker only reads trimmed blocks)')
    body = body.replace('%', '%%')
    body = VAR.sub(lambda m: f'%({m.group(1)})s', body)
    return ' '.join(line.strip() for line in body.strip().splitlines() if line.strip())


def extract() -> dict[str, str]:
    """msgid → first place it appears."""
    found: dict[str, str] = {}
    for top in SOURCES:
        for path in sorted((BACKEND / top).rglob('*')):
            where = str(path.relative_to(BACKEND))
            if path.suffix == '.html':
                text = path.read_text(encoding='utf-8')
                for m in TRANSLATE.finditer(text):
                    found.setdefault(m.group(2), where)
                for m in BLOCK.finditer(text):
                    found.setdefault(_block_msgid(m.group(1), m.group(2)), where)
            elif path.suffix == '.py' and 'migrations' not in path.parts and path.name != 'i18n.py':
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in GETTEXT
                            and node.args and isinstance(node.args[0], ast.Constant)
                            and isinstance(node.args[0].value, str)):
                        found.setdefault(node.args[0].value, where)
    return found


def _unquote(s: str) -> str:
    return re.sub(r'\\(.)', lambda m: {'n': '\n', 't': '\t'}.get(m.group(1), m.group(1)), s)


def parse_po(path: Path = PO) -> dict[str, str]:
    entries: dict[str, str] = {}
    msgid = msgstr = None
    field = None

    def flush():
        if msgid is not None and msgstr is not None:
            entries[msgid] = msgstr
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if line.startswith('msgid '):
            flush()
            msgid, msgstr, field = _unquote(line[7:-1]), None, 'id'
        elif line.startswith('msgstr '):
            msgstr, field = _unquote(line[8:-1]), 'str'
        elif line.startswith('"') and field == 'id':
            msgid += _unquote(line[1:-1])
        elif line.startswith('"') and field == 'str':
            msgstr += _unquote(line[1:-1])
    flush()
    return entries


def mo_bytes(entries: dict[str, str]) -> bytes:
    """The GNU .mo format: header, two tables of (length, offset), then the strings."""
    keys = sorted(entries)
    ids = [k.encode() for k in keys]
    strs = [entries[k].encode() for k in keys]
    n = len(keys)
    start = 7 * 4 + 16 * n
    id_off, str_off, blob = [], [], b''
    for s in ids:
        id_off.append((len(s), start + len(blob)))
        blob += s + b'\0'
    for s in strs:
        str_off.append((len(s), start + len(blob)))
        blob += s + b'\0'
    out = struct.pack('<7I', 0x950412de, 0, n, 7 * 4, 7 * 4 + 8 * n, 0, 0)
    out += b''.join(struct.pack('<2I', *o) for o in id_off)
    out += b''.join(struct.pack('<2I', *o) for o in str_off)
    return out + blob


def problems() -> list[str]:
    po = parse_po()
    out = []
    for msgid, where in extract().items():
        if not po.get(msgid):
            out.append(f'{where}: no Korean for {msgid!r}')
    if not MO.exists() or MO.read_bytes() != mo_bytes(po):
        out.append(f'{MO.relative_to(BACKEND)} is stale: python -m pmserver.i18n compile')
    return out


def _quote(s: str) -> str:
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else 'check'
    if cmd == 'compile':
        MO.write_bytes(mo_bytes(parse_po()))
        print(f'wrote {MO.relative_to(BACKEND)}')
        return 0
    if cmd == 'missing':
        po = parse_po()
        for msgid, where in extract().items():
            if not po.get(msgid):
                print(f'#: {where}\nmsgid {_quote(msgid)}\nmsgstr ""\n')
        return 0
    found = problems()
    print('\n'.join(found) or 'translations ok')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
