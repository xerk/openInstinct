#!/usr/bin/env python3
"""Same as the `openinstant` command, for running straight from a clone: python run.py chat"""
import sys

from openinstant.cli import main

if __name__ == "__main__":
    sys.exit(main())
