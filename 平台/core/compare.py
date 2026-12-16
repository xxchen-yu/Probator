"""多运行横向对比：同一套用例打多个目标/多个版本，出排行与维度矩阵。

与既有的「与基线对比」不同：
  - diff.py   回答「这次改动修好了什么、弄坏了什么」（同一目标的先后两轮）
  - compare.py 回答「这几个智能体/版本谁更强、强在哪一维」（任意多轮）

支持不同被测目标，只要用例集一致；用例集不一致时给出警告并按交集比较。
"""

from __future__ import annotations


def _dimension_of(run):
    """从 summary.by_dimension 取维度通过率。"""
    out = {}
    for bucket in (run.get("summary") or {}).get("by_dimension") or []:
        key = bucket.get("key") or bucket.get("label")
        if not key:
            continue
        out[key] = {
            "label": bucket.get("label") or key,
            "weight": bucket.get("weight") or 0,
            "passed": bucket.get("passed") or 0,
            "total": bucket.get("total") or 0,
            "pass_rate": bucket.get("pass_rate"),
        }
    return out


def _case_status(run):
    status = {}
    for record in run.get("results") or []:
        cid = record.get("id")
        if cid:
            status[cid] = None if record.get("status") == "incomplete" else bool(record.get("passed"))
    return status


def compare_runs(runs):
    """runs: 已加载的 run 记录列表（顺序即基准顺序）。"""
    runs = [run for run in runs or [] if run]
    if len(runs) < 2:
        return {"ok": False, "reason": "至少需要两份运行记录"}

    case_files = {run.get("case_file") for run in runs}
    warning = None
    if len(case_files) > 1:
        warning = "用例集不一致（%s），仅对交集用例做逐例比较" % "、".join(sorted(str(item) for item in case_files))
    if any((run.get("summary") or {}).get("incomplete") for run in runs):
        warning = "；".join(filter(None, [warning, "存在执行未完成记录，不形成完整分数或逐例胜负"]))

    base = runs[0]
    base_status = _case_status(base)
    ids = [cid for cid in base_status]
    for run in runs[1:]:
        other = _case_status(run)
        ids = [cid for cid in ids if cid in other]
    ids = ids[:200]  # 逐例矩阵别撑爆响应

    dims = {}
    for run in runs:
        for key, value in _dimension_of(run).items():
            dims.setdefault(key, {"label": value["label"], "weight": value["weight"]})
    dim_order = sorted(dims, key=lambda key: -float(dims[key].get("weight") or 0))

    rows = []
    for run in runs:
        summary = run.get("summary") or {}
        target = run.get("target") or {}
        rows.append({
            "run_id": run.get("run_id"),
            "target": target.get("name"),
            "target_id": target.get("id"),
            "case_file": run.get("case_file"),
            "score": summary.get("score"),
            "pass_rate": summary.get("pass_rate"),
            "passed": summary.get("passed"),
            "total": summary.get("total"),
            "flaky": summary.get("flaky"),
            "dimensions": _dimension_of(run),
        })
    ranking = sorted((row for row in rows if row.get("score") is not None),
                     key=lambda item: -item["score"])

    # 逐例胜负：相对基准，本运行唯一通过 / 唯一失败
    per_case = []
    for cid in ids:
        flags = [_case_status(run).get(cid) for run in runs]
        per_case.append({"case_id": cid, "passed": flags})

    unique_pass = {}
    unique_fail = {}
    for index, row in enumerate(rows):
        only_pass, only_fail = [], []
        for item in per_case:
            flags = item["passed"]
            if any(flag is None for flag in flags):
                continue
            if flags[index] and not any(flag for j, flag in enumerate(flags) if j != index):
                only_pass.append(item["case_id"])
            if (not flags[index]) and all(flag for j, flag in enumerate(flags) if j != index):
                only_fail.append(item["case_id"])
        unique_pass[row["run_id"]] = only_pass
        unique_fail[row["run_id"]] = only_fail

    return {
        "ok": True,
        "warning": warning,
        "runs": rows,
        "ranking": [{"rank": i + 1, "run_id": row["run_id"], "target": row["target"],
                     "score": row["score"]} for i, row in enumerate(ranking)],
        "dimensions": [
            {"key": key, "label": dims[key]["label"], "weight": dims[key]["weight"],
             "rows": {row["run_id"]: (row["dimensions"].get(key) or {}).get("pass_rate") for row in rows}}
            for key in dim_order
        ],
        "cases": ids,
        "per_case": per_case[:50],
        "unique_pass": unique_pass,
        "unique_fail": unique_fail,
        "case_count": len(ids),
    }
