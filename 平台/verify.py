"""Offline quality checks: Python regressions and browser logic; only loopback fixtures, no external model calls."""
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1
    node = shutil.which("node")
    if not node:
        print("Missing Node.js: JavaScript checks were not run. Install Node.js and retry.", file=sys.stderr)
        return 2
    for test in sorted((ROOT / "tests").glob("test_*.cjs")):
        print("Running " + test.name, flush=True)
        completed = subprocess.run([node, str(test)], cwd=ROOT, check=False)
        if completed.returncode:
            return completed.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
