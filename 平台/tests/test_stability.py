#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""判定稳定性的单测（用假判定器，不花模型调用）。"""

import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

from core import stability  # noqa: E402

PASSED, FAILED = [], []


def case(fn):
    try:
        fn()
        PASSED.append(fn.__name__)
    except AssertionError as exc:
        FAILED.append((fn.__name__, str(exc)))
    return fn


class FlakyJudge:
    """偶数次判定把 L2 判失败，模拟判定器自身抖动。"""

    def __init__(self):
        self.calls = 0

    def evaluate_case(self, case, resp, config, use_judge=True):
        self.calls += 1
        ok = self.calls % 2 == 1
        return {
            "checks": [
                {"id": "L1.status", "passed": True},
                {"id": "L2.judge", "passed": ok},
            ],
            "score": 90.0 if ok else 70.0,
        }


class StableJudge:
    def evaluate_case(self, case, resp, config, use_judge=True):
        return {
            "checks": [
                {"id": "L1.status", "passed": True},
                {"id": "L2.judge", "passed": True},
            ],
            "score": 95.0,
        }


@case
def test_flip_detected():
    result = stability.stability_of_case({}, {}, {}, repeats=4, judge=FlakyJudge())
    assert result["flaky"] == ["L2.judge"], result
    assert result["flip_rate"] == 50.0, result
    assert result["score_spread"] == 20.0, result
    assert result["samples"] == 4, result


@case
def test_stable_judge_has_no_flip():
    result = stability.stability_of_case({}, {}, {}, repeats=3, judge=StableJudge())
    assert result["flaky"] == [], result
    assert result["flip_rate"] == 0.0, result


@case
def test_repeat_lower_than_two_is_clamped():
    result = stability.stability_of_case({}, {}, {}, repeats=1, judge=StableJudge())
    assert result["samples"] == 2, result


@case
def test_summarize_aggregates():
    rows = [
        {"case_id": "A", "checks": 2, "flaky": ["L2.judge"], "flip_rate": 50.0, "score_spread": 20},
        {"case_id": "B", "checks": 2, "flaky": [], "flip_rate": 0.0, "score_spread": 0},
    ]
    summary = stability.summarize(rows)
    assert summary["cases"] == 2, summary
    assert summary["checks"] == 4, summary
    assert summary["flaky_checks"] == 1, summary
    assert summary["flip_rate"] == 25.0, summary
    assert summary["unstable_cases"] == 1, summary
    assert summary["by_check"][0]["check"] == "L2.judge", summary


def main():
    print("通过 %d / %d" % (len(PASSED), len(PASSED) + len(FAILED)))
    for name, err in FAILED:
        print("  FAIL %s: %s" % (name, err))
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
