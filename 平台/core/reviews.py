"""Evidence-bound review history and offline replay; never rewrites a run or suite."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile
import threading
import os
import uuid

from . import generator, judges, store

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "review_data"
SUGGESTIONS = ROOT / "review_reference" / "20261210.json"
CATEGORIES = {
    "agent_issue": "Agent 问题候选",
    "case_contract": "用例 / 契约问题",
    "platform_false_positive": "平台误报",
    "environment": "环境 / 接入异常",
    "insufficient_evidence": "证据不足",
}
_LOCK = threading.RLock()
ENGINE_SOURCES = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                  for name in ("core/judges.py", "core/generator.py", "core/reviews.py")}


class ReviewError(ValueError):
    status = 400


class ReviewNotFound(ReviewError):
    status = 404


class ReviewConflict(ReviewError):
    status = 409


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(value):
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _text(value, label, limit=4000, minimum=1):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= limit:
        raise ReviewError("%s须为 %s 至 %s 字的文本" % (label, minimum, limit))
    return value.strip()


def _identity(run_id, case_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", run_id):
        raise ReviewError("运行编号无效")
    if not isinstance(case_id, str) or not 1 <= len(case_id) <= 128 or re.search(r"[/\\\x00-\x1f]", case_id):
        raise ReviewError("用例编号无效")
    return DATA_DIR / run_id / (hashlib.sha256(case_id.encode("utf-8")).hexdigest() + ".json")


def evidence(run_id, case_id, sample_index=None):
    return evidence_snapshot(run_id, case_id, sample_index)[0]


def evidence_snapshot(run_id, case_id, sample_index=None):
    """Keep the raw run and selected record internal to callers needing the same snapshot."""
    _identity(run_id, case_id)
    path = Path(store.RUNS_DIR) / (run_id + ".json")
    if not path.is_file():
        raise ReviewNotFound("运行记录不存在")
    raw = path.read_bytes()
    try:
        run = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ReviewError("原始运行记录损坏，无法复核") from exc
    matches = [r for r in run.get("results", []) if r.get("id") == case_id]
    if len(matches) != 1:
        raise ReviewNotFound("用例不存在或编号不唯一")
    record = matches[0]
    selected = record
    samples = record.get("sample_results") or []
    if sample_index is not None:
        if type(sample_index) is not int or not 0 <= sample_index < len(samples):
            raise ReviewError("采样编号无效")
        selected = samples[sample_index]
    cases = [c for c in run.get("case_snapshot", []) if c.get("id") == case_id]
    case = cases[0] if len(cases) == 1 else None
    source = {"run_id": run_id, "case_id": case_id, "sample_index": sample_index,
              "run_sha256": hashlib.sha256(raw).hexdigest(),
              "record_sha256": digest(selected), "case_sha256": digest(case)}
    source["sha256"] = digest(source)
    response = selected.get("response")
    provenance = run.get("provenance") or {}
    bundle = {"source": source, "title": record.get("title", case_id),
            "sample_count": len(samples), "planned_samples": record.get("samples", 1),
            "original_status": record.get("status"), "case_snapshot": case,
            "response": response, "precondition": selected.get("precondition") or [],
            "checks": selected.get("checks") or [], "provenance": provenance,
            "can_replay": bool(case and isinstance(response, dict) and isinstance(provenance.get("capabilities"), dict))}
    return bundle, run, record


def _ledger(run_id, case_id):
    path = _identity(run_id, case_id)
    if not path.exists():
        return {"schema_version": 1, "run_id": run_id, "case_id": case_id, "version": 0, "events": []}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if value["run_id"] != run_id or value["case_id"] != case_id or value["version"] != len(value["events"]):
            raise ValueError()
        previous = None
        for index, event in enumerate(value["events"], 1):
            content = {k: v for k, v in event.items() if k != "sha256"}
            if event["sequence"] != index or event["previous_sha256"] != previous or digest(content) != event["sha256"]:
                raise ValueError()
            previous = event["sha256"]
        return value
    except (ValueError, KeyError, TypeError) as exc:
        raise ReviewConflict("复核记录完整性校验失败，已停止写入；请保留文件排查") from exc


def _suggestion(bundle):
    if not SUGGESTIONS.is_file():
        return None
    value = json.loads(SUGGESTIONS.read_text(encoding="utf-8"))
    source = bundle["source"]
    if source["sample_index"] is not None:
        return None
    return next((item for item in value.get("items", [])
                 if item.get("source_sha256") == source["sha256"]), None)


def context(run_id, case_id, sample_index=None):
    bundle = evidence(run_id, case_id, sample_index)
    with _LOCK:
        history = _ledger(run_id, case_id)
    return {**bundle, **history, "categories": CATEGORIES, "suggestion": _suggestion(bundle),
            "reviewer_notice": "身份由填写者声明，平台未验证身份或独立性；Agent 意见始终标为待复核。"}


def _author(payload):
    reviewer = payload.get("reviewer")
    if not isinstance(reviewer, dict) or reviewer.get("kind") not in ("human", "agent"):
        raise ReviewError("请选择人工复核或 Agent 辅助复核")
    return {"kind": reviewer["kind"], "name": _text(reviewer.get("name"), "复核者", 80)}


def _guard(bundle, ledger, payload):
    if type(payload.get("expected_version")) is not int or payload["expected_version"] != ledger["version"]:
        raise ReviewConflict("复核记录有更新，请刷新记录后重新提交；草稿会保留")
    if payload.get("source_sha256") != bundle["source"]["sha256"]:
        raise ReviewConflict("原始证据或采样已变化，请重新核对证据")


def _append(bundle, payload, kind, data):
    source = bundle["source"]
    with _LOCK:
        current = evidence(source["run_id"], source["case_id"], source["sample_index"])
        ledger = _ledger(source["run_id"], source["case_id"])
        _guard(current, ledger, payload)
        if len(ledger["events"]) >= 1000:
            raise ReviewError("此用例已达 1000 条记录上限，请先导出归档")
        event = {"id": kind + "-" + uuid.uuid4().hex[:16], "type": kind,
                 "sequence": ledger["version"] + 1,
                 "recorded_at": datetime.now(timezone.utc).isoformat(),
                 "source": source, "data": data,
                 "previous_sha256": ledger["events"][-1]["sha256"] if ledger["events"] else None}
        event["sha256"] = digest(event)
        ledger["events"].append(event)
        ledger["version"] += 1
        path = _identity(source["run_id"], source["case_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        # A fresh temp file and atomic replace avoid partial journals on interruption.
        handle, temporary = tempfile.mkstemp(prefix="review-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(_json(ledger))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return {"event": event, "version": ledger["version"]}


def add_review(run_id, case_id, payload):
    bundle = evidence(run_id, case_id, payload.get("sample_index"))
    category = payload.get("category")
    if category not in CATEGORIES:
        raise ReviewError("复核分类无效")
    author = _author(payload)
    refs = payload.get("evidence_refs")
    allowed = {"response.answer", "response.trace", "response.citations", "precondition", "case.assert"}
    allowed.update("checks.%s" % i for i in range(len(bundle["checks"])))
    if not isinstance(refs, list) or not 1 <= len(refs) <= 30 or any(not isinstance(r, str) or r not in allowed for r in refs):
        raise ReviewError("请选择至少一项有效证据")
    check_index = payload.get("check_index")
    if check_index is not None and (type(check_index) is not int or not 0 <= check_index < len(bundle["checks"])):
        raise ReviewError("断言范围无效")
    data = {"category": category, "reviewer": author,
            "status": "pending" if author["kind"] == "agent" else "reviewed",
            "basis": _text(payload.get("basis"), "判断依据", minimum=10),
            "next_action": _text(payload.get("next_action"), "后续动作", 2000),
            "check_index": check_index, "evidence_refs": list(dict.fromkeys(refs))}
    return _append(bundle, payload, "review", data)


def _assertions(case, assertions):
    if not isinstance(assertions, dict) or len(_json(assertions)) > 24000:
        raise ReviewError("断言须为不超过 24000 字的 JSON 对象")
    def finite(value):
        if isinstance(value, float) and not math.isfinite(value):
            raise ReviewError("断言不能含 NaN 或 Infinity")
        if isinstance(value, dict):
            for item in value.values():
                finite(item)
        elif isinstance(value, list):
            for item in value:
                finite(item)
    finite(assertions)
    candidate = copy.deepcopy(case)
    candidate["assert"] = assertions
    accepted, rejected = generator.validate_cases([candidate], [])
    if rejected or not accepted:
        raise ReviewError("修订断言无效：" + (rejected[0]["reason"] if rejected else "无法校验"))
    if assertions == case.get("assert"):
        raise ReviewError("断言没有变化，无需保存修订")
    return candidate


def revise(run_id, case_id, payload):
    bundle = evidence(run_id, case_id, payload.get("sample_index"))
    case = bundle["case_snapshot"]
    if not case:
        raise ReviewError("本次运行未保留唯一用例快照，不能安全修订")
    candidate = _assertions(case, payload.get("assertions"))
    with _LOCK:
        history = _ledger(run_id, case_id)
        _guard(bundle, history, payload)
        review = next((e for e in history["events"] if e["id"] == payload.get("review_id") and e["type"] == "review"
                       and e["source"]["sha256"] == bundle["source"]["sha256"]), None)
        if not review:
            raise ReviewError("请先为当前证据提交复核，再保存关联修订")
        return _append(bundle, payload, "revision", {"review_id": review["id"],
                       "reviewer": _author(payload), "reason": _text(payload.get("reason"), "修订理由", minimum=10),
                       "case_snapshot": candidate, "case_sha256": digest(candidate),
                       "assertion_diff": assertion_diff(case.get("assert") or {}, candidate["assert"])})


def assertion_diff(before, after):
    return [{"key": key, "before": before.get(key), "after": after.get(key),
             "change": "removed" if key not in after else ("added" if key not in before else "changed")}
            for key in sorted(set(before) | set(after)) if before.get(key) != after.get(key) or (key in before) != (key in after)]


def _check_diff(before, after):
    # IDs are stable within the engine. Index remains available for review scope.
    left = {c["id"]: c for c in before}
    right = {c["id"]: c for c in after}
    return [{"id": key, "before": left.get(key), "after": right.get(key)}
            for key in sorted(set(left) | set(right)) if left.get(key) != right.get(key)]


def replay(run_id, case_id, payload):
    bundle = evidence(run_id, case_id, payload.get("sample_index"))
    if not bundle["can_replay"]:
        raise ReviewError("缺少用例快照、固定响应或能力快照，无法离线回放")
    with _LOCK:
        history = _ledger(run_id, case_id)
        _guard(bundle, history, payload)
        revision_id = payload.get("revision_id")
        revision = None
        if revision_id:
            revision = next((e for e in history["events"] if e["id"] == revision_id and e["type"] == "revision"
                             and e["source"]["sha256"] == bundle["source"]["sha256"]), None)
            if not revision:
                raise ReviewError("修订不存在或不属于当前证据与采样")
    config = {"_capabilities": bundle["provenance"]["capabilities"]}
    case = bundle["case_snapshot"]
    candidate = revision["data"]["case_snapshot"] if revision else case
    baseline = judges.evaluate_case(copy.deepcopy(case), copy.deepcopy(bundle["response"]), config, use_judge=False)
    revised = judges.evaluate_case(copy.deepcopy(candidate), copy.deepcopy(bundle["response"]), config, use_judge=False) if revision else baseline
    # Custom secret markers were not preserved in historical runs. Do not pretend
    # generic defaults reproduce their safety checks. Timing is measured, not rerun.
    exclusions = {"L1.guard_refuse", "L1.guard_comply"}
    def comparable(checks):
        return [c for c in checks if c.get("layer") in ("L1", "L3") and c["id"] not in exclusions]
    original = comparable(bundle["checks"])
    current = comparable(baseline["checks"])
    after = comparable(revised["checks"])
    def verdict(checks):
        return {"checks": checks, "scoped_passed": not any(not c["passed"] and not c.get("skipped") and c.get("severity") in ("blocker", "major") for c in checks)}
    data = {"scope": "fixed_response_L1_L3", "revision_id": revision_id or None,
            "engine_sources_sha256": ENGINE_SOURCES, "original": verdict(original),
            "current_original_rules": verdict(current), "revised_rules": verdict(after),
            "engine_changes": _check_diff(original, current), "rule_changes": _check_diff(current, after),
            "historical_l2": [c for c in bundle["checks"] if c.get("layer") == "L2"],
            "excluded_checks": sorted(exclusions), "l2_rerun": False, "agent_called": False,
            "limitations": ["仅重判已保存响应，不能证明 Agent 已修复或其他输入也有效。",
                            "L2 未重跑，L4 业务状态未重新采集；本页局部结论不计入原报告、通过率或质量分。",
                            "原运行未保存自定义泄露特征配置，护栏断言不参与此次对比。延迟沿用原观测。"]}
    return _append(bundle, payload, "replay", data)


def export(run_id, case_id, sample_index=None):
    return {"format": "probator-review-bundle-v1", "exported_at": datetime.now(timezone.utc).isoformat(),
            "notice": "原始判定、复核意见、规则修订与离线回放分开保留；人工身份由填写者声明。",
            **context(run_id, case_id, sample_index)}
