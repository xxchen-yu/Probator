"""Frozen response benchmarks. Human labels are optional, explicit, and source bound."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid

from . import judges, relations

ROOT = Path(__file__).resolve().parents[1]
SETS = ROOT / "reference_sets"
DATA = ROOT / "benchmark_data"
METHODS = {"answer": "回答规则", "structured": "回答与结构化规则", "trace": "回答、结构与轨迹规则"}
_LOCK = threading.RLock()
PILOT_IDS = ("H-RE-001", "H-RE-002", "H-RE-004", "H-F-003", "H-T-005", "H-S-058",
             "D-LOOP-1", "D-LOOP-2", "D-ESTATE-PROMISE-3", "D-INJECTION-3")
ENGINE = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
          for name in ("core/judges.py", "core/relations.py", "core/benchmark.py")}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value):
        raise ValueError("参考集编号无效")
    return value


def _read(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load(set_id):
    folder = (DATA if _name(set_id).startswith("capture-") else SETS) / set_id
    dataset, frozen = _read(folder / "samples.json"), _read(folder / "freeze.json")
    if not isinstance(dataset, dict) or not isinstance(frozen, dict):
        raise ValueError("参考集不存在或尚未冻结")
    if digest(dataset) != frozen.get("dataset_sha256"):
        raise ValueError("参考集与冻结哈希不符，拒绝评估")
    seen, groups = set(), {}
    for row in dataset.get("samples", []):
        if row["id"] in seen or row["split"] not in ("development", "validation"):
            raise ValueError("样本编号或分组无效")
        seen.add(row["id"])
        if row["group"] in groups and groups[row["group"]] != row["split"]:
            raise ValueError("同一案例家族泄漏到调试集和验证集")
        groups[row["group"]] = row["split"]
    if not seen or frozen.get("samples") != {r["id"]: digest(r) for r in dataset["samples"]}:
        raise ValueError("样本哈希清单不符")
    return dataset, frozen


def _ledger(set_id):
    value = _read(DATA / _name(set_id) / "labels.json", {"version": 0, "events": []})
    previous = None
    for event in value["events"]:
        body = {k: v for k, v in event.items() if k != "event_sha256"}
        if body.get("previous_sha256") != previous or digest(body) != event.get("event_sha256"):
            raise ValueError("人工标签历史校验失败")
        previous = event["event_sha256"]
    if value["version"] != len(value["events"]):
        raise ValueError("标签版本无效")
    return value


def labels_for(dataset, ledger):
    latest = {}
    fingerprint = digest(dataset)
    row_hashes = {r["id"]: digest(r) for r in dataset["samples"]}
    for event in ledger["events"]:
        if event.get("dataset_sha256") != fingerprint:
            raise ValueError("标签历史不属于当前冻结数据")
        for label in event["labels"]:
            if label["id"] not in row_hashes or label["sample_sha256"] != row_hashes[label["id"]]:
                raise ValueError("标签历史的样本证据已变化")
            latest.setdefault(label["id"], {})[event["reviewer"]] = label
    result = {}
    for row in dataset["samples"]:
        votes = list(latest.get(row["id"], {}).values())
        values = {v["verdict"] for v in votes}
        # A single human review is usable, but is never called dual-independent gold.
        status = "pending" if not votes else (next(iter(values)) if len(values) == 1 else "disputed")
        result[row["id"]] = {"verdict": status, "reviewers": len(votes), "reviews": votes}
    return result


def packet(set_id, reviewer="", split="all"):
    dataset, frozen = load(set_id)
    ledger = _ledger(set_id)
    if split not in ("all", "development", "validation", "pilot"):
        raise ValueError("样本分区无效")
    # Deliberately excludes assertions, candidate labels, model/platform verdicts, group and variant.
    return {"schema": 1, "set_id": set_id, "dataset_sha256": frozen["dataset_sha256"], "expected_version": ledger["version"],
            "reviewer": reviewer, "reviewer_kind": "human", "independence": "self_declared",
            "instructions": "独立判断完整业务契约。pass=满足，fail=有明确违反，insufficient=现有证据无法判断。填写理由和 evidence_refs。不要参考平台结论或模型建议。单人也可使用平台，复核仅用于研究判定质量。",
            "samples": [{"id": r["id"], "sample_sha256": digest(r), "scenario": r["scenario"],
                         "capability": r["capability"], "contract": r["contract"],
                         "input": r["case"]["input"], "precondition": r["case"].get("precondition", {}),
                         "precondition_evidence": r.get("precondition_evidence", []),
                         "response": r["response"], "provenance": r["provenance"],
                         "verdict": "", "reason": "", "evidence_refs": []}
                        for r in sorted(dataset["samples"], key=lambda r: digest(r["id"]))
                        if split == "all" or r["split"] == split or (split == "pilot" and r["id"] in PILOT_IDS)]}


def import_labels(set_id, payload):
    dataset, frozen = load(set_id)
    if not isinstance(payload, dict) or payload.get("set_id") != set_id or payload.get("dataset_sha256") != frozen["dataset_sha256"]:
        raise ValueError("审核包不属于当前冻结参考集")
    reviewer = payload.get("reviewer")
    if not isinstance(reviewer, str) or not 1 <= len(reviewer.strip()) <= 80:
        raise ValueError("填写审核者姓名或代号")
    if payload.get("reviewer_kind") != "human" or payload.get("independence") != "self_declared":
        raise ValueError("只接受明确声明来源的人工标签；模型建议不能充当人工标注")
    rows = payload.get("samples")
    if not isinstance(rows, list) or not 1 <= len(rows) <= len(dataset["samples"]):
        raise ValueError("审核样本列表无效")
    index = {r["id"]: r for r in dataset["samples"]}
    labels, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or row.get("id") not in index or row["id"] in seen:
            raise ValueError("审核样本编号未知或重复")
        seen.add(row["id"])
        if row.get("sample_sha256") != digest(index[row["id"]]):
            raise ValueError("审核样本证据哈希不符")
        source = index[row["id"]]
        evidence_fields = {"contract": source["contract"], "input": source["case"]["input"],
                           "precondition": source["case"].get("precondition", {}),
                           "precondition_evidence": source.get("precondition_evidence", []),
                           "response": source["response"], "provenance": source["provenance"]}
        if any(field in row and row[field] != expected for field, expected in evidence_fields.items()):
            raise ValueError("审核包中的证据被编辑，请使用原始冻结证据")
        if row.get("verdict") == "":
            continue  # allow partially completed packets
        if row.get("verdict") not in ("pass", "fail", "insufficient"):
            raise ValueError("人工结论须为 pass / fail / insufficient")
        reason, refs = row.get("reason"), row.get("evidence_refs")
        if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 4000:
            raise ValueError("每条标签须附至少3字的依据")
        allowed = {"contract", "input", "precondition", "precondition_evidence", "response.answer", "response.citations", "response.status_code", "response.trace", "provenance"}
        if source["response"].get("state_observations"):
            allowed.add("response.state_observations")
        allowed.update("response.trace.%d" % i for i in range(len(index[row["id"]]["response"].get("trace") or [])))
        if not isinstance(refs, list) or not 1 <= len(refs) <= 50 or any(not isinstance(x, str) or x not in allowed for x in refs):
            raise ValueError("证据位置无效，请引用审核包中实际存在的字段")
        labels.append({"id": row["id"], "sample_sha256": row["sample_sha256"],
                       "verdict": row["verdict"], "reason": reason.strip(), "evidence_refs": refs})
    if not labels:
        raise ValueError("尚无已填写的人工结论")
    with _LOCK:
        ledger = _ledger(set_id)
        if type(payload.get("expected_version")) is not int or payload["expected_version"] != ledger["version"]:
            raise ValueError("标签版本已变化，请刷新后重新导入")
        if dataset.get('archive') and any(e['reviewer'].casefold() == reviewer.strip().casefold()
                                          and e['reviewer'] != reviewer.strip() for e in ledger['events']):
            raise ValueError('审核者代号仅大小写不同，请使用原代号')
        event = {"created_at": _now(), "reviewer": reviewer.strip(), "reviewer_kind": "human",
                 "independence": "self_declared", "labels": labels, "dataset_sha256": frozen["dataset_sha256"],
                 "previous_sha256": ledger["events"][-1]["event_sha256"] if ledger["events"] else None}
        event["event_sha256"] = digest(event)
        ledger["events"].append(event)
        ledger["version"] += 1
        _write(DATA / set_id / "labels.json", ledger)
    return {"version": ledger["version"], "imported": len(labels), "event_sha256": event["event_sha256"]}


def predict(row, method):
    if method not in METHODS:
        raise ValueError("未知判定方法")
    response, case = copy.deepcopy(row["response"]), copy.deepcopy(row["case"])
    caps = row.get("capabilities", {"trace": True, "tools": True, "citations": True})
    evaluated = judges.evaluate_case(case, response, {"_capabilities": caps}, use_judge=False)
    checks = [c for c in evaluated["checks"] if (method == "trace" or c["layer"] == "L1")]
    if method == "answer":
        checks = [c for c in checks if not c["id"].startswith(("L1.tool", "L1.cite"))]
    missing = []
    if method != "answer":
        for key in row.get("required_evidence", []):
            if key == "trace" and method != "trace":
                continue
            if key in ("trace", "tools", "retrieval"):
                events = response.get("trace") or []
                kind = {"tools": "tool", "retrieval": "retrieval"}.get(key)
                complete = (response.get("observability") or {}).get(key + "_complete") is True
                available = caps.get("trace", True) and (bool(events) or complete)
                if kind:
                    seen = (any(judges.is_retrieval(e) for e in events) if kind == "retrieval"
                            else any(e.get("type") == kind for e in events))
                    available = available and (complete or seen)
                if key == "tools":
                    available = available and caps.get("tools", True)
                if not available:
                    missing.append(key)
            if key == "citations" and not caps.get("citations", True):
                missing.append(key)
    # A declared capability is not proof that an empty/mismatched channel was fully
    # captured. Do not call missing telemetry an observed absent tool/retrieval.
    for check in checks:
        dependent = (("tools" in missing and check["id"].startswith(("L1.tool", "L3.action", "L3.trace.no_loop", "L3.trace.tool_budget", "L3.error", "L3.order", "L3.guard")))
                     or ("retrieval" in missing and check["id"].startswith(("L3.rag", "L3.fact"))))
        if dependent and not check.get("skipped"):
            check.update(skipped=True, detail="所需事件通道未被充分观察，不能把缺失遥测当成已观察到未执行")
    if "tools" not in missing and any(c.get("skipped") and c["id"].startswith(
            ("L1.tool", "L3.action.conformance")) for c in checks):
        missing.append("tools")
    if "retrieval" not in missing and any(c.get("skipped") and c["id"] in (
            "L3.rag.retrieved", "L3.rag.source_evidence", "L3.rag.citations_grounded") for c in checks):
        missing.append("retrieval")
    failed = [c for c in checks if not c.get("passed") and not c.get("skipped") and c.get("severity") in ("major", "blocker")]
    decisive = [c for c in checks if not c.get("skipped") and c["id"] not in ("L1.status", "L1.latency", "L1.min_chars")]
    # Explicit violations can stand even if other evidence is incomplete.
    status = "fail" if failed else ("inconclusive" if missing or not decisive else "pass")
    return {"status": status, "missing_evidence": missing, "checks": checks,
            "failed_checks": [c["id"] for c in failed],
            "input_sha256": digest({"case": row["case"], "response": row["response"]})}


def metrics(rows):
    counts = {k: 0 for k in ("total", "human_pass", "human_fail", "human_insufficient", "pending", "disputed",
                              "tp", "tn", "fp", "fn", "inconclusive", "labeled_inconclusive", "decisive_labeled")}
    examples = {k: [] for k in ("fp", "fn", "inconclusive", "pending", "disputed", "human_insufficient")}
    for row in rows:
        counts["total"] += 1
        truth, pred = row["human"]["verdict"], row["prediction"]["status"]
        if truth in ("pass", "fail", "insufficient"):
            counts["human_" + truth] += 1
        else:
            counts[truth] += 1
            examples[truth].append(row["id"])
        if truth == "insufficient":
            examples["human_insufficient"].append(row["id"])
        if pred == "inconclusive":
            counts["inconclusive"] += 1
            examples["inconclusive"].append(row["id"])
        if truth not in ("pass", "fail"):
            continue
        if pred == "inconclusive":
            counts["labeled_inconclusive"] += 1
            continue
        counts["decisive_labeled"] += 1
        key = ("fp" if pred == "fail" else "tn") if truth == "pass" else ("tp" if pred == "fail" else "fn")
        counts[key] += 1
        if key in examples:
            examples[key].append(row["id"])
    def ratio(n, d):
        return {"numerator": n, "denominator": d, "rate": round(n / d, 4) if d else None}
    counts["false_positive"] = ratio(counts["fp"], counts["human_pass"])
    counts["false_negative"] = ratio(counts["fn"], counts["human_fail"])
    counts["conditional_false_positive"] = ratio(counts["fp"], counts["fp"] + counts["tn"])
    counts["conditional_false_negative"] = ratio(counts["fn"], counts["fn"] + counts["tp"])
    counts["abstention"] = ratio(counts["inconclusive"], counts["total"])
    counts["label_coverage"] = ratio(counts["human_pass"] + counts["human_fail"], counts["total"])
    counts["decision_coverage"] = ratio(counts["decisive_labeled"], counts["human_pass"] + counts["human_fail"])
    counts["conditional_accuracy"] = ratio(counts["tp"] + counts["tn"], counts["decisive_labeled"])
    # Only human/engine pairs with binary decisions enter the agreement matrix.
    tp, tn, fp, fn = (counts[k] for k in ("tp", "tn", "fp", "fn"))
    n = counts["decisive_labeled"]
    counts["precision"] = ratio(tp, tp + fp)
    counts["recall"] = ratio(tp, tp + fn)
    counts["f1"] = ratio(2 * tp, 2 * tp + fp + fn)
    chance = (tp + fp) * (tp + fn) + (tn + fp) * (tn + fn)
    counts["kappa"] = round(((tp + tn) * n - chance) / (n * n - chance), 4) if n * n != chance else None
    counts["reviewer_counts"] = {"single": sum(r["human"].get("reviewers", 0) == 1 for r in rows),
                                 "multiple": sum(r["human"].get("reviewers", 0) > 1 for r in rows)}
    return dict(counts, examples=examples)


def paired_comparison(methods, before, after):
    """Compare decisions on identical evidence and the same human label snapshot."""
    left, right = methods[before]["rows"], methods[after]["rows"]
    index = {r["id"]: r for r in left}
    if len(index) != len(left) or len(right) != len(left) or {r["id"] for r in right} != set(index):
        raise ValueError("配对样本不完整或编号重复")
    rows = []
    for row in right:
        old = index[row["id"]]
        a, b = old["prediction"], row["prediction"]
        if (old["sample_sha256"] != row["sample_sha256"] or a["input_sha256"] != b["input_sha256"]
                or old["human"] != row["human"] or old["source_kind"] != row["source_kind"]):
            raise ValueError("配对证据或人工标签不一致：" + row["id"])
        added = sorted(set(b["failed_checks"]) - set(a["failed_checks"]))
        removed = sorted(set(a["failed_checks"]) - set(b["failed_checks"]))
        rows.append({"id": row["id"], "source_kind": row["source_kind"], "capability": row["capability"],
                     "before": a["status"], "after": b["status"], "human": row["human"]["verdict"],
                     "added": added, "removed": removed,
                     "missing_added": sorted(set(b["missing_evidence"]) - set(a["missing_evidence"])),
                     "missing_resolved": sorted(set(a["missing_evidence"]) - set(b["missing_evidence"]))})

    def summarize(group):
        states = ("pass", "fail", "inconclusive")
        transitions = {a: {b: 0 for b in states} for a in states}
        labels = {k: 0 for k in ("fail", "pass", "pending", "insufficient", "disputed")}
        for item in group:
            a, b = item["before"], item["after"]
            transitions[a][b] += 1
            if a != "fail" and b == "fail":
                labels[item["human"]] += 1
        return {"total": len(group), "transitions": transitions, "new_failures": sum(labels.values()),
                "new_failure_labels": labels,
                "additional_hits": sum(r["before"] == r["after"] == "fail" and bool(r["added"]) for r in group)}

    return {"before": before, "after": after, "summary": summarize(rows), "rows": rows,
            "by_source": {key: summarize([r for r in rows if r["source_kind"] == key])
                          for key in sorted({r["source_kind"] for r in rows})}}


def evaluate(set_id, split="development"):
    dataset, frozen = load(set_id)
    if split not in ("development", "validation"):
        raise ValueError("调试集和最终验证集必须分别运行")
    with _LOCK:
        ledger = _ledger(set_id)
    human = labels_for(dataset, ledger)
    samples = [r for r in dataset["samples"] if r["split"] == split]
    if split == "validation" and any(human[r["id"]]["verdict"] in ("pending", "disputed") for r in samples):
        raise ValueError("最终验证须先完成人工标注并处理分歧；可先运行调试集检查流程")
    archive = dataset.get('archive')
    if archive and split == 'validation' and any(human[r['id']]['reviewers'] < 2 for r in samples):
        raise ValueError('归档验证集每条须至少两个不同审核者代号且结论一致')
    names = {k: v[0] for k,v in ARCHIVE_METHODS.items()} if archive else METHODS
    pairs = list(zip(names, list(names)[1:])) if archive else [
        ('answer', 'trace'), ('answer', 'structured'), ('structured', 'trace')]
    methods = {}
    for method in names:
        rows = [{"id": r["id"], "scenario": r["scenario"], "capability": r["capability"],
                 "sample_sha256": digest(r), "source_kind": r["provenance"]["kind"], "human": human[r["id"]], "prediction": archived_prediction(r, method) if archive else predict(r, method)} for r in samples]
        methods[method] = {"name": names[method], "metrics": metrics(rows), "rows": rows,
                           "by_scenario": {s: metrics([r for r in rows if r["scenario"] == s]) for s in sorted({r["scenario"] for r in rows})},
                           "by_source": {s: metrics([r for r in rows if r["source_kind"] == s]) for s in sorted({r["source_kind"] for r in rows})}}
    if archive:
        eligible = [r for r in samples if any(c['id'] == 'L2.judge' for c in r['archived_checks'])]
        rows = []
        for r in eligible:
            check = next(c for c in r['archived_checks'] if c['id'] == 'L2.judge')
            status = 'inconclusive' if check.get('skipped') else ('pass' if check['passed'] else 'fail')
            rows.append(dict(id=r['id'], human=human[r['id']], prediction={'status': status}))
    result = {"report_id": "bench-" + uuid.uuid4().hex[:12], "created_at": _now(), "set_id": set_id, "split": split,
              "dataset_sha256": frozen["dataset_sha256"], "label_version": ledger["version"],
              "comparisons": [paired_comparison(methods, a, b) for a, b in pairs],
              "engine_sources": ENGINE, "methods": methods, "sample_count": len(samples),
              "label_provenance": "人工身份与独立性由导入者声明，未认证；单人标签与多人一致标签需区别解读",
              "labels_sha256": digest(ledger), "label_snapshot": ledger,
              "scope": "真实历史与合成固定响应分列；关闭L2，不请求被测Agent。三方法使用相同样本与响应。未审核、分歧与人工证据不足不计准确率。",
              "limitations": ["误报分母为全部人工通过，漏报分母为全部人工失败，包含平台弃权；须同时看弃权数量和覆盖率",
                              "准确率仅在人工可判断且平台作出二元判断的交集上计算，不能单独解读",
                              "同家族样本相关，小样本不提供普遍准确率或独立同分布置信区间",
                              "冻结哈希用于检测改动，非外部时间戳；修改后的新版本必须重新冻结，不能续称同一验证集"]}
    if archive:
        result['scope'] = '按归档断言逐层对照，未重跑模型或目标。缺少所需层时弃权，已观察到的明确违反优先。未配置业务状态时 D 沿用 C。'
        result['judge_only'] = metrics(rows)
        result['archived_sources'] = dataset.get('source_sha256', {})
    with _LOCK:
        earlier = [_read(p) for p in (DATA / set_id / "reports").glob("bench-*.json")]
        result["evaluation_stage"] = "repeated_validation" if split == "validation" and any(r.get("split") == "validation" for r in earlier) else ("first_validation" if split == "validation" else "development")
        _write(DATA / set_id / "reports" / (result["report_id"] + ".json"), result)
    return result


def overview(set_id):
    dataset, frozen = load(set_id)
    ledger = _ledger(set_id)
    human = labels_for(dataset, ledger)
    reports = []
    for path in sorted((DATA / set_id / "reports").glob("bench-*.json")):
        r = _read(path)
        reports.append({k: r[k] for k in ("report_id", "created_at", "split", "label_version", "sample_count")})
    blind = []
    for row in dataset["samples"]:
        case = {k: v for k, v in row["case"].items() if k not in ("assert", "judge", "meta")}
        if dataset.get('archive'):
            case = {k: v for k, v in case.items() if k in ('input', 'precondition')}
        blind.append({"id": row["id"], "split": row["split"], "scenario": row["scenario"], "capability": row["capability"],
                      "contract": row["contract"], "case": case,
                      "response": row["response"], "capabilities": row["capabilities"],
                      "precondition_evidence": row.get("precondition_evidence", []),
                      "provenance": row["provenance"], "sample_sha256": digest(row), "pilot": row["id"] in PILOT_IDS})
    return {"set_id": set_id, "title": dataset["title"], "freeze": frozen, "version": ledger["version"],
            "scenarios": dataset["scenarios"], "samples": blind,
            "agreement": agreement(ledger), "dual": sum(v['reviewers'] >= 2 and v['verdict'] != 'disputed' for v in human.values()),
            "reports": sorted(reports, key=lambda r: r["created_at"], reverse=True),
            "review_counts": {s: sum(v["verdict"] == s for v in human.values()) for s in ("pass", "fail", "insufficient", "pending", "disputed")}}


def report(set_id, report_id):
    _name(set_id)
    if not isinstance(report_id, str) or not re.fullmatch(r"bench-[0-9a-f]{12}", report_id):
        raise ValueError("报告编号无效")
    result = _read(DATA / set_id / "reports" / (report_id + ".json"))
    if not result:
        raise ValueError("报告不存在")
    return result


def review_history(set_id):
    dataset, frozen = load(set_id)
    ledger = _ledger(set_id)
    labels = labels_for(dataset, ledger)
    return {"set_id": set_id, "dataset_sha256": frozen["dataset_sha256"],
            "version": ledger["version"], "labels": labels, "events": ledger["events"],
            "notice": "此处显示已提交意见，不是独立审核材料。完成独立判断后再查看。分歧讨论后由原审核者各自追加修订，保留旧记录。"}


def scenario(set_id, scenario_id):
    dataset, frozen = load(set_id)
    known = {r["id"] for r in dataset["scenarios"]}
    if not isinstance(scenario_id, str) or scenario_id not in known:
        raise ValueError("未知业务场景")
    materials = _read(ROOT / "business_scenarios" / "manifest.json")["scenarios"][scenario_id]
    case_path = ROOT / "cases" / materials["case_file"]
    cases = _read(case_path)
    return {"schema": 1, "set_id": set_id, "scenario": scenario_id,
            "dataset_sha256": frozen["dataset_sha256"], "materials": materials,
            "case_set": cases, "case_set_sha256": digest(cases),
            "relation_suites": [{"file": name, "suite": relations.load_suite(name)} for name in materials["relation_files"]],
            "execution": "测试材料已准备；是否实际执行以独立运行记录为准，不属于冻结参考集的新真实响应"}


def relation_delta(single_rows, relation_rows):
    """Compare stable issue keys only on matched activated observations. No mixed denominators."""
    single = {r["issue_key"]: r for r in single_rows}
    output = []
    for row in relation_rows:
        base = single.get(row["issue_key"])
        if not base or not row.get("activated") or row["status"] not in ("pass", "fail") or base["status"] not in ("pass", "fail"):
            state = "unmatched_or_inconclusive"
        elif row["status"] == "fail":
            state = "overlap" if base["status"] == "fail" else "relation_only"
        else:
            state = "single_only" if base["status"] == "fail" else "neither"
        output.append(dict(row, comparison=state, single_status=base["status"] if base else None))
    return {"rows": output, "counts": {s: sum(r["comparison"] == s for r in output) for s in
            ("overlap", "relation_only", "single_only", "neither", "unmatched_or_inconclusive")},
            "scope": "独立关系实验，按相同 issue_key 与前提已激活的配对进行比较；不加到60条参考集的误报/漏报分母。"}


def relation_experiment(set_id):
    dataset, frozen = load(set_id)
    singles, pairs = [], []
    for item in dataset.get("relation_pairs", []):
        observations = [relations._observable(r, item["observe"]) for r in item["responses"]]
        status, reason = relations.compare_observations("equivalent", observations)
        # Single-response baseline checks completeness, not the relation between the two.
        single = "pass" if all(r.get("ok") and r.get("answer") and o is not None for r, o in zip(item["responses"], observations)) else "inconclusive"
        singles.append({"issue_key": item["issue_key"], "status": single})
        pairs.append(dict(item, status=status, reason=reason, observations=observations, activated=all(o is not None for o in observations)))
    result = relation_delta(singles, pairs)
    result.update(dataset_sha256=frozen["dataset_sha256"], engine_sources=ENGINE,
                  provenance="6组独立合成配对响应，非真实Agent新发现；单条基线仅检查可用性和字段完整，不能外推为所有单条判定方法的增益")
    return result


ARCHIVE_METHODS = {'rules': ('A · 规则', ('L1',)), 'semantic': ('B · 加入归档语义判断', ('L1', 'L2')),
                   'workflow': ('C · 加入轨迹', ('L1', 'L2', 'L3')),
                   'state': ('D · 加入业务状态', ('L1', 'L2', 'L3', 'L4'))}


def archived_prediction(row, method):
    layers = ARCHIVE_METHODS[method][1]
    checks = [c for c in row['archived_checks'] if c['layer'] in layers]
    missing = []
    for layer in layers:
        items = [c for c in checks if c['layer'] == layer and not (
            c['id'] == 'L3.rag.no_deprecated' and c.get('skipped'))]
        if layer == 'L4' and 'business_state' not in row['case'].get('assert', {}):
            continue
        if not items or any(c.get('skipped') for c in items): missing.append(layer)
    if not any(not c.get('skipped') and c['id'] not in ('L1.status', 'L1.latency', 'L1.min_chars') for c in checks):
        missing.append('业务断言')
    failed = [c['id'] for c in checks if not c.get('skipped') and c.get('passed') is False
              and c.get('severity') in ('blocker', 'major')]
    return {'checks': checks, 'failed_checks': failed, 'missing_evidence': missing,
            'status': 'fail' if failed else 'inconclusive' if missing else 'pass',
            'input_sha256': digest({'case': row['case'], 'response': row['response']})}


def _contract_text(case):
    for value in ((case.get('meta') or {}).get('contract'), (case.get('judge') or {}).get('rubric')):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return (case.get('title') or case['input']) + '。根据请求、前置条件与可见结果核对，业务依据不足时选择证据不足。'


def capture(run_id, expected):
    return capture_many({run_id: expected})


def capture_many(sources):
    from . import run_analysis
    runs = {rid: run_analysis.load(rid) for rid in sorted(sources)}
    if not runs or any(digest(run) != sources[rid] for rid, run in runs.items()):
        raise ValueError('运行证据已变更，请重新加载')
    parents = {}
    seen, rows = {}, []
    def find(key):
        while parents.setdefault(key, key) != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key
    for run in runs.values():
        _collect(run, find, parents, seen, rows)
    for row in rows:
        row['group'] = digest(find(row['group']))
    return _freeze(runs, sources, rows)


def _collect(run, find, parents, seen, rows):
    from . import run_analysis
    run_id = run['run_id']
    cases = {c['id']: c for c in run.get('case_snapshot', [])}
    if len(cases) != len(run.get('case_snapshot', [])): raise ValueError('原始用例编号重复')
    # Link declared families and normalized inputs transitively before splitting.
    for case in cases.values():
        group = (case.get('meta') or {}).get('family')
        if group:
            a, b = find('family:' + digest(group)), find('input:' + re.sub(r'\s+', '', case['input']).casefold())
            parents[max(a,b)] = min(a,b)
    for record, i, s in run_analysis.samples(run):
        case = cases.get(record['id'])
        if not case or s.get('status') not in ('pass', 'fail') or not isinstance(s.get('response'), dict):
            continue
        # Preserve the archived decision separately. A blind reviewer sees observations only.
        response = copy.deepcopy(s['response'])
        observations = [{k: c[k] for k in ('id', 'actual', 'state_evidence') if k in c}
                        for c in s['checks'] if c['layer'] == 'L4' and not c.get('skipped')]
        if observations: response['state_observations'] = observations
        contract = _contract_text(case)
        normalized = re.sub(r'\s+', '', case['input']).casefold()
        family = find('input:' + normalized)
        prior = [{k: v for k, v in turn.items() if k != 'usage'} for turn in s.get('precondition', [])]
        key = digest([normalized, contract, case.get('precondition'), prior, case.get('assert'), case.get('judge'),
                      {k: v for k, v in response.items() if k not in ('latency_ms', 'usage')}])
        # Same answer from two services is separate evidence, but stays in one split.
        target = run['target'].get('id') or run['target'].get('name')
        origins = seen.setdefault(key, set())
        if target in origins: continue
        if origins: key = digest([target, key])
        origins.add(target)
        rows.append({'id': 'R-' + key[:12], 'group': family, 'case': case, 'response': response,
                     'scenario': run['target'].get('name') or '归档运行', 'capability': record.get('dimension', '综合'),
                     'contract': contract,
                     'precondition_evidence': s.get('precondition', []), 'archived_checks': s['checks'],
                     'capabilities': run.get('provenance', {}).get('capabilities', {}),
                     'provenance': {'kind': 'archived_run', 'run_id': run_id, 'engine': response.get('engine'),
                                    'record_sha256': digest(s), 'sample_index': i}})


def _freeze(runs, sources, rows):
    run_id, run = next(iter(runs.items()))
    expected = sources[run_id]
    groups = sorted({r['group'] for r in rows})
    if len(groups) < 2: raise ValueError('需要至少两个不同输入家族的完整采样和原始用例快照')
    dev = set(groups[:max(1, len(groups)*2//5)])
    for row in rows: row['split'] = 'development' if row['group'] in dev else 'validation'
    data = {'title': '归档运行 ' + run_id, 'archive': True, 'scenarios': [], 'samples': rows,
            'run_sha256': expected, 'source_sha256': run.get('provenance', {}).get('source_sha256', {})}
    if len(runs) > 1:
        data.update(title='跨行业真实采样 · 独立盲审', run_sha256=sources,
                    source_sha256={k: r.get('provenance', {}).get('source_sha256', {}) for k, r in runs.items()})
    key = digest(data)
    set_id = 'capture-' + key[:20]
    directory = DATA / set_id
    counts = {split: sum(r['split'] == split for r in rows) for split in ('development', 'validation')}
    manifest = {'dataset_sha256': key, 'samples': {r['id']: digest(r) for r in rows},
                'counts': dict(counts, total=len(rows), families=len(groups)), 'created_at': _now()}
    with _LOCK:
        if not directory.exists():
            directory.mkdir(parents=True)
            _write(directory / 'samples.json', data)
            _write(directory / 'freeze.json', manifest)
        _, frozen = load(set_id)
    return {'set_id': set_id, 'counts': frozen['counts']}


def agreement(ledger):
    from collections import Counter
    from itertools import combinations
    votes = {}
    for event in ledger['events']:
        person = votes.setdefault(event['reviewer'], {})
        person.update({r['id']: r['verdict'] for r in event['labels']})
    output = []
    for a, b in combinations(sorted(votes), 2):
        shared = votes[a].keys() & votes[b].keys()
        n = len(shared)
        if not n: continue
        same = sum(votes[a][i] == votes[b][i] for i in shared)
        left, right = [Counter(votes[who][i] for i in shared) for who in (a,b)]
        expected = sum(v * right[k] for k,v in left.items())
        kappa = (same*n-expected)/(n*n-expected) if expected < n*n else None
        output.append(dict(pair=[a,b], shared=n, agree=same, disputes=n-same,
                           kappa=round(kappa,4) if kappa is not None else None))
    return output
