"""Windowed entry point for the packaged Windows workspace."""

import sys

from harness.worlds.native.__main__ import main

raise SystemExit(main(["--gui", *sys.argv[1:]]))
