"""判定稳定性：对**同一份响应**重复判定 N 次，统计断言翻转率。

为什么单独做这件事：多采样解决的是"被测大模型不确定"，但判定器本身也是 LLM
（L2 语义判定），它同样会抖。如果同一个回答两次判定结论不同，那这份报告就不可信。

做法：固定 response，重复跑 L1+L2+L3，按断言 id 统计 pass/fail 是否翻转。
L1/L3 是确定性的，翻转只可能来自 L2；因此翻转率就是判定器自身噪声的直接度量。
"""

from __future__ import annotations

import collections


def _check_map(verdict):
    return {
        item["id"]: bool(item["passed"])
        for item in verdict.get("checks") or []
        if not item.get("skipped")
    }


def stability_of_case(case, response, config, repeats=3, judge=None):
    """重复判定同一响应，返回翻转断言与整体通过率波动。"""
    from . import judges as default_judge

    judge = judge or default_judge
    samples = []
    scores = []
    judgments = []
    l2_completed = l2_skipped = 0
    for _ in range(max(int(repeats or 1), 2)):
        verdict = judge.evaluate_case(case, response, config, use_judge=True)
        samples.append(_check_map(verdict))
        scores.append(verdict.get("score") or 0.0)
        judgments.append({"sample": len(samples), "score": verdict.get("score"),
                          "l2": [c for c in verdict.get("checks") or [] if c.get("id") == "L2.judge"]})
        for check in verdict.get("checks") or []:
            if check.get("id") == "L2.judge":
                l2_skipped += int(bool(check.get("skipped")))
                l2_completed += int(not check.get("skipped"))

    ids = sorted({cid for sample in samples for cid in sample})
    flaky = []
    for cid in ids:
        values = {sample[cid] for sample in samples if cid in sample}
        if len(values) > 1:
            flaky.append(cid)
    return {
        "checks": len(ids),
        "flaky": flaky,
        "flip_rate": round(len(flaky) / float(len(ids)) * 100, 1) if ids else 0.0,
        "scores": [round(float(item or 0), 2) for item in scores],
        "score_spread": round(max(scores) - min(scores), 2) if scores else 0.0,
        "samples": len(samples),
        "l2_completed": l2_completed,
        "l2_skipped": l2_skipped,
        "l2_validated": l2_completed == len(samples) and l2_skipped == 0,
        "judgments": judgments,
    }


def summarize(results):
    """聚合多条用例的稳定性结果。"""
    total_checks = sum(item.get("checks") or 0 for item in results)
    total_flaky = sum(len(item.get("flaky") or []) for item in results)
    unstable_cases = [item for item in results if item.get("flaky")]
    worst = sorted(results, key=lambda item: item.get("flip_rate") or 0, reverse=True)[:5]
    return {
        "cases": len(results),
        "checks": total_checks,
        "flaky_checks": total_flaky,
        "flip_rate": round(total_flaky / float(total_checks) * 100, 1) if total_checks else 0.0,
        "unstable_cases": len(unstable_cases),
        "l2_completed": sum(item.get("l2_completed", 0) for item in results),
        "l2_skipped": sum(item.get("l2_skipped", 0) for item in results),
        "l2_validated_cases": sum(bool(item.get("l2_validated")) for item in results),
        "max_score_spread": max([item.get("score_spread") or 0 for item in results] or [0]),
        "worst": [
            {
                "case_id": item.get("case_id"),
                "flip_rate": item.get("flip_rate"),
                "flaky": item.get("flaky")[:5],
                "score_spread": item.get("score_spread"),
            }
            for item in worst
            if item.get("flaky")
        ],
        "by_check": _by_check(results),
    }


def _by_check(results, limit=10):
    counter = collections.Counter()
    for item in results:
        for cid in item.get("flaky") or []:
            counter[cid] += 1
    return [{"check": cid, "cases": count} for cid, count in counter.most_common(limit)]
