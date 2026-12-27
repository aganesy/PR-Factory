"""Run every discovered test and the full offline 5 x 20 exercise before release."""
from pathlib import Path
import os
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


def require_complete(result):
    if (not result.wasSuccessful() or not result.testsRun or result.skipped
            or result.expectedFailures or result.unexpectedSuccesses):
        raise SystemExit("Release blocked: all tests must run and pass")


def main():
    if not __debug__:
        raise SystemExit("Operational assertions require Python without -O")
    os.chdir(ROOT)
    suite = unittest.defaultTestLoader.discover("tests")
    require_complete(unittest.TextTestRunner(verbosity=2).run(suite))
    subprocess.run([sys.executable, "tests/operational.py", "--rounds", "20"], check=True)


if __name__ == "__main__":
    main()
