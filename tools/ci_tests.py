"""Run the named mandatory suites without silently accepting skipped tests."""
import sys
import unittest


def main(names):
    if not names:
        raise SystemExit("Name at least one mandatory suite")
    suite = unittest.TestSuite()
    for name in names:
        group = unittest.defaultTestLoader.loadTestsFromName(name)
        if not group.countTestCases():
            raise SystemExit(f"Empty mandatory suite {name}")
        suite.addTests(group)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.testsRun or result.skipped:
        raise SystemExit("Mandatory suite was empty or skipped tests")
    return int(not result.wasSuccessful())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
