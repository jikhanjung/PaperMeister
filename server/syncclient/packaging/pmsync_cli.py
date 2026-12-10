"""Frozen entry of pmsync(.exe): the command line, as `python -m pmsync`."""
import sys

from pmsync.cli import main

if __name__ == '__main__':
    sys.exit(main())
