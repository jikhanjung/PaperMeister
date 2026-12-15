"""The server image has neither PyQt6 nor peewee. The core modules the server uses
must import without them (devlog 20261207_P01, "코어 나눠 쓰기").

Run in a subprocess so modules imported by other tests don't hide a missing one.
"""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

# Where papermeister/ lives: the repository root here, /app in the image's test stage.
# find_spec locates the package without importing it.
CORE_ROOT = Path(importlib.util.find_spec('papermeister').submodule_search_locations[0]).parent

#: Grow this list as each stage's core is split out (S3 text_extract, S6 biblio by pages, …).
SERVER_CORE = [
    'papermeister.ocr_layout',
    'papermeister.figures',
    'papermeister.pdfdoc',
    'papermeister.figure_client',
    'papermeister.ocr',
    'papermeister.biblio',
    'papermeister.ocr_text',
    'papermeister.search_rank',
    'papermeister.doi_guard',
    'papermeister.ref_match',
    'papermeister.figure_store',
    'papermeister.figure_link',
    'papermeister.figure_panels',
    'papermeister.figure_detect',
    'papermeister.figure_review',
    'papermeister.figure_prompts',
    'papermeister.figure_segs',
    'papermeister.desktop_rows',
    'papermeister.review_client',
]

PROBE = """
import importlib, sys
for name in sys.argv[1:]:
    importlib.import_module(name)
print(','.join(sorted(m for m in ('PyQt6', 'peewee') if m in sys.modules)))
"""


def test_server_core_imports_without_qt_or_peewee(tmp_path):
    # paths.py honours PAPERMEISTER_DATA_DIR; the image points it inside /app/data.
    # biblio opens its log file at import, so logs/ must exist first (ocr.py creates
    # it too) — an import side effect to move to the entry point in S6.
    (tmp_path / 'logs').mkdir()
    env = {**os.environ, 'PAPERMEISTER_DATA_DIR': str(tmp_path)}
    done = subprocess.run([sys.executable, '-c', PROBE, *SERVER_CORE], cwd=CORE_ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == '', f'pulled in: {done.stdout.strip()}'
