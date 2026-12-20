#!/usr/bin/env python3
"""Run only tests after the last completed test in the interrupted CI job."""
import sys
import unittest

LAST_COMPLETED = "test_site.ProjectFiles.test_evidence_digest_respects_total_excerpt_word_budget_per_publisher"

def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item

def main():
    discovered = list(flatten(unittest.defaultTestLoader.discover("tests")))
    ids = [test.id() for test in discovered]
    try:
        marker = ids.index(LAST_COMPLETED)
    except ValueError:
        print(f"Resume marker not found: {LAST_COMPLETED}", file=sys.stderr)
        return 2
    remaining = discovered[marker + 1:]
    print(f"Resume point: {LAST_COMPLETED}")
    print(f"Running {len(remaining)} remaining tests; earlier passing tests are skipped.")
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(remaining))
    return 0 if result.wasSuccessful() else 1

if __name__ == "__main__":
    raise SystemExit(main())
