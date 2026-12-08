import sys
from pathlib import Path

# Run from a checkout (server/syncclient), the Zotero source needs the desktop's
# papermeister/ core at the repository root, two levels up.
_REPO = Path(__file__).resolve().parents[3]
if (_REPO / 'papermeister').is_dir() and str(_REPO) not in sys.path:
    sys.path.append(str(_REPO))

from .cli import main  # noqa: E402

raise SystemExit(main())
