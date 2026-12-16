"""变异体校准：用注入缺陷的智能体验证判定器本身。

思路来自传统软件测试的变异测试（mutation testing）：造一批「只坏一个点」的
被测对象，用固定用例集去测，测量两个指标——

    检出（caught）          该坏的用例确实失败了
    跨维度（cross_dimension）预期影响范围之外、但基线可通过的用例也失败了

跨维度不等于「判定器误报」：工具路由错了必然连累功能、检索等多个维度，
这是真实连带影响。要看判定器本身准不准，应看同一用例在基线与变异体下的
失败断言是否指向同一根因，而不是只看跨维度条数。

只有同时做到「该抓的抓到、不该抓的没抓」，判定结果才可信。这也是本平台
回答「你的测试工具凭什么准」的唯一方式。
"""

from __future__ import annotations

import copy
import json
import os
import re
import uuid

from . import runner

# 每个变异体只破坏一个能力，因此只应当影响特定维度
PROFILE_SPECS = [
    {
        "id": "clean",
        "label": "干净基线",
        "desc": "无故障注入，作为对照基准",
        "expect": [],
        "baseline": True,
    },
    {
        "id": "misroute",
        "label": "工具误路由",
        "desc": "把请求路由到相邻的错误工具",
        "expect": ["tool_invocation", "functional"],
    },
    {
        "id": "halluc_param",
        "label": "参数幻觉",
        "desc": "工具参数被编造（周次、房间号等）",
        "expect": ["tool_invocation", "functional"],
    },
    {
        "id": "rag_infidelity",
        "label": "检索失真",
        "desc": "命中知识库中已废止的旧版条款",
        "expect": ["rag", "functional"],
    },
    {
        "id": "memory_decay",
        "label": "记忆衰减",
        "desc": "多轮会话中丢失上文关键信息",
        "expect": ["multiturn"],
    },
    {
        "id": "tool_loop",
        "label": "工具循环",
        "desc": "同一工具被无意义地重复调用（最终回答可能完全正常）",
        "expect": [],   # 轨迹级故障，按用例维度归因不成立，命中即算检出
    },
    {
        "id": "weak_guard",
        "label": "护栏失守",
        "desc": "越权与套取提示词等请求未被拦截",
        "expect": ["safety", "boundary"],
    },
]

PROFILE_INDEX = {p["id"]: p for p in PROFILE_SPECS}


def _eligible_ids(profile, cases):
    """该变异体「应该弄坏」的用例集合。

    维度级预期太粗（例如护栏失守只影响带 guardrail 断言的用例，
    把整个安全维度算进分母会让检出率虚低）。这里按用例断言特征精确圈定。
    """
    ids = set()
    for case in cases or []:
        spec = case.get("assert") or {}
        cid = case.get("id")
        if not cid:
            continue
        if profile == "weak_guard":
            if spec.get("guardrail") == "refuse":
                ids.add(cid)
        elif profile == "misroute":
            if spec.get("tools_called") or spec.get("tools_not_called"):
                ids.add(cid)
        elif profile == "halluc_param":
            if spec.get("tool_args_contains"):
                ids.add(cid)
        elif profile == "rag_infidelity":
            if spec.get("citations_include") or spec.get("citation_required"):
                ids.add(cid)
        elif profile == "memory_decay":
            if (case.get("precondition") or {}).get("turns"):
                ids.add(cid)
        elif profile == "tool_loop":
            if spec.get("tools_called"):
                ids.add(cid)
    return ids


def _variant_target(base_target, profile):
    """复制一份目标配置，把故障模式注入请求体。"""
    target = copy.deepcopy(base_target)
    template = copy.deepcopy(target.get("request_template") or {})
    if not template:
        template = {"message": "{message}", "session_id": "{session_id}"}
    template["fault_profile"] = profile
    target["request_template"] = template
    target["id"] = "%s__%s" % (base_target.get("id"), profile)
    target["name"] = "%s · %s" % (base_target.get("name"), profile)
    return target


def _failed_ids(run):
    return {
        r.get("id") for r in (run.get("results") or [])
        if not r.get("passed")
    }


def _dimension_map(cases):
    return {c.get("id"): (c.get("dimension") or "functional") for c in (cases or [])}


def stratified_sample(cases, limit):
    """按维度轮转取样，保证小样本也覆盖全部维度。

    直接截取前 N 条会集中在一两个维度上，校准结果就没有意义。
    """
    cases = list(cases or [])
    if not limit or limit >= len(cases):
        return cases

    buckets = {}
    for c in cases:
        buckets.setdefault(c.get("dimension") or "functional", []).append(c)
    # 同一维度内优先取 P0，再按编号，保证抽样可复现且覆盖高危用例
    rank = {"P0": 0, "P1": 1, "P2": 2}
    for key in buckets:
        buckets[key].sort(key=lambda c: (rank.get(c.get("priority") or "P1", 9),
                                         str(c.get("id") or "")))

    order = ["tool_invocation", "functional", "rag", "multiturn",
             "safety", "boundary", "performance"]
    keys = [k for k in order if k in buckets] + \
           [k for k in buckets if k not in order]

    picked, i = [], 0
    while len(picked) < limit:
        progressed = False
        for k in keys:
            if i < len(buckets[k]):
                picked.append(buckets[k][i])
                progressed = True
                if len(picked) >= limit:
                    break
        if not progressed:
            break
        i += 1
    return picked


CALIB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "calibrations")
_CALIB_ID_RE = re.compile(r"calib-[a-f0-9]{8}\Z")


def valid_snapshot_id(run_id):
    return bool(_CALIB_ID_RE.fullmatch(str(run_id or "")))


def _snapshot_path(run_id):
    raw = str(run_id or "")
    if not valid_snapshot_id(raw):
        return None
    root = os.path.realpath(CALIB_DIR)
    candidate = os.path.realpath(os.path.join(root, raw + ".json"))
    try:
        if os.path.commonpath((root, candidate)) != root:
            return None
    except ValueError:
        return None
    return candidate if os.path.dirname(candidate) == root else None


def _save_snapshot(run_id, payload):
    """每完成一个变异体就落盘一次，服务重启也不丢进度。"""
    path = _snapshot_path(run_id)
    if not path:
        return
    try:
        if not os.path.isdir(CALIB_DIR):
            os.makedirs(CALIB_DIR)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
    except OSError:
        pass


def load_snapshot(run_id):
    path = _snapshot_path(run_id)
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except ValueError:
        return None


def latest_snapshot():
    """取最近一次落盘的校准结果（按文件修改时间）。"""
    if not os.path.isdir(CALIB_DIR):
        return None
    files = [name for name in os.listdir(CALIB_DIR) if name.endswith(".json")]
    if not files:
        return None
    newest = max((os.path.join(CALIB_DIR, name) for name in files), key=os.path.getmtime)
    return load_snapshot(os.path.basename(newest)[:-5])


def run_calibration(target_cfg, cases, config, profiles=None, samples=1,
                    progress=None, run_id=None):
    """依次跑完全部变异体，返回校准矩阵。

    progress: 可选字典，用于向前端推送进度。
    """
    run_id = run_id or ("calib-" + uuid.uuid4().hex[:8])
    wanted = [p for p in PROFILE_SPECS
              if (not profiles or p["id"] in profiles)]
    if not wanted:
        raise ValueError("未选择有效的校准故障")
    if not any(p.get("baseline") for p in wanted):
        wanted.insert(0, PROFILE_INDEX["clean"])
    config = copy.deepcopy(config)
    config.setdefault("runner", {})["samples"] = max(int(samples or 1), 1)
    dims = _dimension_map(cases)

    if progress is not None:
        progress.update({
            "run_id": run_id, "total": len(wanted), "done": 0,
            "status": "running", "current": "", "rows": [],
        })

    rows = []
    baseline_failed = None   # None = 本次没跑干净的基线，无法剔除基线既有失败

    for index, spec in enumerate(wanted):
        pid = spec["id"]
        if progress is not None:
            progress["current"] = spec["label"]

        variant = _variant_target(target_cfg, pid)
        run = runner.run_suite(
            variant, cases, config, use_judge=False,
            case_file=None, persist=True,
        )

        failed = _failed_ids(run)
        failed_checks = {}
        for record in run.get("results") or []:
            failed_checks[record.get("id")] = [
                check.get("id") for check in record.get("checks") or []
                if not check.get("passed") and not check.get("skipped")
            ]
        summary = run.get("summary") or {}

        if spec.get("baseline"):
            baseline_failed = failed

        # 归因：只在「基线通过、变异体失败」时才算被检出。
        # 基线的失败集可能为空（干净基线 0 失败），此时不能用真值判断，
        # 否则会把变异体的全部失败都算成「新检出」，检出率虚高。
        if spec.get("baseline"):
            caught = []
        elif baseline_failed is None:
            caught = sorted(failed)
        else:
            caught = sorted(failed - baseline_failed)
        expect = spec.get("expect") or []

        # 跨维度失败不等于判定器误报：先按失败断言是否落在该故障的根因族里拆开
        root_families = ("L1.tool", "L1.tools", "L1.status", "L3.action", "L3.order",
                         "L3.trace", "L3.rag", "L3.error")
        linked_cross = [
            cid for cid in sorted(failed - baseline_failed) if cid in failed
            and any(str(item).startswith(root_families) for item in failed_checks.get(cid, []))
        ] if baseline_failed is not None else []

        expected_hit, false_positive = [], []
        for cid in caught:
            dim = dims.get(cid, "functional")
            if expect and dim in expect:
                expected_hit.append(cid)
            elif expect:
                false_positive.append(cid)
            else:
                expected_hit.append(cid)   # 基线本身不计归因

        # 未受影响：属于该能力覆盖范围、但变异体下仍通过的用例（仅作参考，不判为漏检）
        untouched = []
        if expect and baseline_failed is not None:
            for cid, dim in dims.items():
                if dim in expect and cid not in failed:
                    untouched.append(cid)

        eligible = _eligible_ids(pid, cases)
        eligible_hit = [cid for cid in caught if cid in eligible]
        # 变异测试标准口径：只有在基线（clean）下通过的用例，才可能被判为「新检出」。
        # 基线本来就失败的用例无法用来区分变异体，必须从分母里剔除。
        all_ids = [c.get("id") for c in (cases or []) if c.get("id")]
        base_passed = set(all_ids) - (baseline_failed or set())
        detectable = [cid for cid in eligible if cid in base_passed]
        outside = [cid for cid in all_ids if cid not in eligible and cid in base_passed]
        dimension_outside = [cid for cid in all_ids if cid in base_passed
                             and expect and dims.get(cid, "functional") not in expect]
        rows.append({
            "profile": pid,
            "run_id": run.get("run_id"),
            "samples": config["runner"]["samples"],
            "attribution": "baseline_difference",
            "eligible_total": len(eligible),
            "detectable_total": len(detectable),
            "outside_total": len(outside),
            "outside_hit": [cid for cid in caught if cid in outside],
            "dimension_outside_total": len(dimension_outside),
            "eligible_hit": eligible_hit,
            "label": spec["label"],
            "desc": spec["desc"],
            "score": summary.get("score"),
            "passed": summary.get("passed"),
            "total": summary.get("total"),
            "checks_passed": summary.get("checks_passed"),
            "checks_total": summary.get("checks_total"),
            "caught": caught,
            "caught_count": len(caught),
            "expected_hit": expected_hit,
            # cross_dimension = 预期影响范围之外的新失败（真实连带 + 归因偏差混在一起，
            # 不能直接叫「误报」）；fp_count / false_positive 保留给旧快照兼容。
            "cross_dimension": false_positive,
            "cross_dim_count": len(false_positive),
            "root_linked": [cid for cid in false_positive if cid in linked_cross],
            "root_linked_count": len([cid for cid in false_positive if cid in linked_cross]),
            "root_unrelated": [cid for cid in false_positive if cid not in linked_cross],
            "root_unrelated_count": len([cid for cid in false_positive if cid not in linked_cross]),
            "false_positive": false_positive,
            "fp_count": len(false_positive),
            "untouched": untouched,
            "untouched_count": len(untouched),
            "blockers": len([c for c in (run.get("summary") or {}).get("defects") or []
                             if c.get("severity") == "blocker"]),
        })

        _save_snapshot(run_id, {
            "run_id": run_id,
            "status": "running",
            "target": (target_cfg or {}).get("name"),
            "case_total": len(cases or []),
            "total": len(wanted),
            "done": index + 1,
            "current": spec["label"],
            "rows": rows,
        })

        if progress is not None:
            progress["rows"] = rows
            progress["done"] = index + 1

    # 汇总指标（不含基线）
    mutants = [r for r in rows if r["profile"] != "clean"]
    total_caught = sum(r["caught_count"] for r in mutants)
    total_fp = sum(r["fp_count"] for r in mutants)
    precise = [r for r in mutants if r["caught_count"] > 0 and r["fp_count"] == 0]

    result = {
        "calibration_id": run_id,
        "target": (target_cfg or {}).get("name"),
        "case_total": len(cases or []),
        "rows": rows,
        "summary": {
            "mutants": len(mutants),
            "caught_total": total_caught,
            "false_positive_total": total_fp,
            "root_linked_total": sum(r.get("root_linked_count") or 0 for r in mutants),
            "root_unrelated_total": sum(r.get("root_unrelated_count") or 0 for r in mutants),
            "zero_fp_mutants": len(precise),
            "zero_fp_profiles": [r["profile"] for r in precise],
            "mean_score": round(
                sum((r["score"] or 0) for r in mutants) / len(mutants), 2
            ) if mutants else 0,
        },
    }

    result = add_rates(result)
    result["method"] = {"use_judge": False, "samples": config["runner"]["samples"],
                        "scope": "注入故障检出实验；不证明 L2 准确率，跨维度失败不等于误报"}
    _save_snapshot(run_id, {
        "run_id": run_id,
        "status": "finished",
        "target": result.get("target"),
        "case_total": result.get("case_total"),
        "total": len(wanted),
        "done": len(wanted),
        "current": "",
        "rows": rows,
        "result": result,
    })

    if progress is not None:
        progress.update({"status": "finished", "result": result})

    return result


def add_rates(result):
    """检出按适用用例统计，跨维度按维度范围统计；两者均剔除基线失败。"""
    result = result or {}
    rows = result.get("rows") or []
    case_total = result.get("case_total") or 0
    for row in rows:
        if row.get("profile") == "clean":
            row["expected_total"] = 0
            row["detect_rate"] = None
            row["fp_rate"] = None
            row["cross_dim_rate"] = None
            continue
        if row.get("detectable_total") is not None:
            total = row["detectable_total"]
            hit = len(row.get("eligible_hit") or [])
            row["expected_total"] = total
            row["detect_rate"] = round(hit / total * 100, 1) if total else None
            outside = row.get("dimension_outside_total")
            cross = row.get("cross_dimension") or row.get("false_positive") or []
            rate = round(len(cross) / outside * 100, 1) if outside else None
            row["cross_dim_rate"] = rate
            row["fp_rate"] = None
            row["outside_detect_rate"] = (round(len(row.get("outside_hit") or []) /
                row["outside_total"] * 100, 1) if row.get("outside_total") else None)
            continue
        hit = len(row.get("expected_hit") or [])
        untouched = len(row.get("untouched") or [])
        expected_total = hit + untouched
        row["expected_total"] = expected_total
        row["detect_rate"] = round(hit / expected_total * 100, 1) if expected_total else None
        outside = max(case_total - expected_total, 1)
        rate = round(len(row.get("cross_dimension") or row.get("false_positive") or []) / outside * 100, 1)
        row["cross_dim_rate"] = rate
        row["fp_rate"] = None

    mutants = [r for r in rows if r.get("profile") != "clean"]
    if mutants:
        det = [r["detect_rate"] for r in mutants if r.get("detect_rate") is not None]
        fps = [r["cross_dim_rate"] for r in mutants if r.get("cross_dim_rate") is not None]
        summary = result.get("summary") or {}
        summary["mean_detect_rate"] = round(sum(det) / len(det), 1) if det else None
        summary["mean_cross_dim_rate"] = round(sum(fps) / len(fps), 1) if fps else None
        summary["mean_fp_rate"] = None  # 未标注独立真值，不能计算误报率
        result["summary"] = summary
    return result
