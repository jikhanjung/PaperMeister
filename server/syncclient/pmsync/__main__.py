import sys
from pathlib import Path

# Run from a checkout (server/syncclient), the Zotero source needs the desktop's
# papermeister/ core at the repository root, two levels up.
# Unzipped from the server's download page, papermeister/ sits beside pmsync/ instead.
for _root in Path(__file__).resolve().parents[1:4]:
    if (_root / 'papermeister').is_dir():
        if str(_root) not in sys.path:
            sys.path.append(str(_root))
        break

from .cli import main  # noqa: E402

raise SystemExit(main())
