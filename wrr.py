"""Start here: python wrr.py --help"""
import sys

if sys.version_info < (3, 11):
    sys.exit("Python 3.11 or newer is needed")

from wow_run_reports.cli import main

if __name__ == "__main__":
    sys.exit(main())
