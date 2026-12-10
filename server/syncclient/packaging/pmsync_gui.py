"""Frozen entry of PaperMeisterSync(.exe): the window. Arguments pass through (`--self-test`)."""
import sys

from pmsync.cli import main

if __name__ == '__main__':
    sys.exit(main(['gui', *sys.argv[1:]]))
