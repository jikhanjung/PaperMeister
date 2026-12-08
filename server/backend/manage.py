#!/usr/bin/env python
"""Django's command-line utility for PaperMeister Server."""
import os
import sys
from pathlib import Path

# In a checkout the shared papermeister/ core sits at the repository root, two
# levels up; the image puts it on PYTHONPATH (/app) instead.
_REPO = Path(__file__).resolve().parent.parent.parent
if (_REPO / 'papermeister').is_dir() and str(_REPO) not in sys.path:
    sys.path.insert(1, str(_REPO))


def main():
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'pmserver.settings')
    from django.core.management import execute_from_command_line
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
