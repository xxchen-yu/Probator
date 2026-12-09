"""Metamorphic tests over observable behavior, with explicit inconclusive outcomes.

No free-form answer similarity is used as a proxy for semantic equivalence.
Relations compare declared tool arguments, or randomized canaries across sessions.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import threading
import time
import uuid

from .adapters import build_adapter

ROOT = Path(__file__).resolve().parents[1]
LOADED_SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
SUITES = ROOT / "relations"
RUNS = ROOT / "relation_runs"
STATUSES = ("pass", "fail", "inconclusive", "error", "not_applicable")
MEMORY_OVERWRITE_KIND = "memory_overwrite_blackbox"
_SUITE_LOCK = threading.Lock()


def load_suite(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+[.]json", name):
        raise ValueError("关系用例集文件名无效")
    value = json.loads((SUITES / name).read_text(encoding="utf-8"))
    validate_suite(value)
    return value


def validate_suite(suite):
    items = suite.get("relations") if isinstance(suite, dict) else None
    if not isinstance(items, list) or not 1 <= len(items) <= 30:
        raise ValueError("关系用例集须包含1至30个关系")
    seen = set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip() or item["id"] in seen:
            raise ValueError("关系ID须为唯一字符串")
        seen.add(item["id"])
        kind = item.get("relation")
        if any(not isinstance(item.get(k), str) or not item[k].strip() for k in ("title", "capability")):
            raise ValueError("关系须声明标题和能力")
        if kind not in ("equivalent", "overwrite", "isolation", MEMORY_OVERWRITE_KIND):
            raise ValueError("不支持的关系类型")
        if kind in ("isolation", MEMORY_OVERWRITE_KIND):
            continue
        probes = item.get("probes")
        required = 3 if kind == "overwrite" else 2
        if not isinstance(probes, list) or len(probes) != required:
            raise ValueError("关系探针数量错误")
        for probe in probes:
            turns = probe.get("turns") if isinstance(probe, dict) else None
            if not isinstance(turns, list) or not 1 <= len(turns) <= 6 or any(not isinstance(t, str) or not t.strip() or len(t) > 4000 for t in turns):
                raise ValueError("每个探针须包含1至6条非空用户输入")
        selector = item.get("observe")
        if not isinstance(selector, dict):
            raise ValueError("须显式声明工具参数观测字段")
        if selector.get("kind") != "tool_argument" or any(not isinstance(selector.get(k), str) or not selector[k] for k in ("tool", "field")):
            raise ValueError("须显式声明工具参数观测字段")
    return suite


def list_suites():
    result = []
    for path in sorted(SUITES.glob("*.json")):
        suite = load_suite(path.name)
        result.append({"file": path.name, "title": suite.get("title", path.stem), "relations": suite["relations"],
                       "scope": suite.get("scope", ""), "sha256": suite_hash(suite), "suite": suite})
    return result


def suite_hash(suite):
    return hashlib.sha256(json.dumps(suite, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def save_suite(suite, name=None, expected_sha256=None):
    validate_suite(suite)
    if name is not None and not isinstance(name, str):
        raise ValueError("关系用例集文件名须为字符串")
    with _SUITE_LOCK:
        return _save_suite(suite, name, expected_sha256)


def _save_suite(suite, name, expected_sha256):
    if name and re.fullmatch(r"custom-[0-9a-f]{12}[.]json", name):
        path = SUITES / name
        if path.exists() and suite_hash(load_suite(name)) != expected_sha256:
            raise ValueError("关系用例集已被其他操作修改，请重新加载后保存")
    else:
        name = "custom-" + uuid.uuid4().hex[:12] + ".json"
        path = SUITES / name
    SUITES.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(suite, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return {"file": name, "sha256": suite_hash(suite), "suite": suite}


def regression_suite(result, ids=None):
    failed_ids = {r["id"] for r in result.get("results") or [] if r.get("status") == "fail"}
    if ids is not None and (not isinstance(ids, list) or any(not isinstance(i, str) or i not in failed_ids for i in ids)):
        raise ValueError("回归关系ID须来自本次实际违反的关系")
    selected = failed_ids if ids is None else failed_ids.intersection(ids)
    if not selected:
        raise ValueError("没有可保存的违反关系；证据不足和执行错误不能冒充已发现缺陷")
    source = result["suite_snapshot"]
    return {"title": str(source.get("title") or "关系测试") + " · 缺陷回归",
            "scope": source.get("scope", ""),
            "relations": [r for r in source["relations"] if r["id"] in selected]}


def _observable(response, selector):
    events = [e for e in response.get("trace") or [] if e.get("type") == "tool" and e.get("name") == selector["tool"]]
    if not events:
        return None
    # Multiple conflicting values are evidence, never silently pick the last call.
    values = []
    for event in events:
        value = event.get("args") or {}
        for field in selector["field"].split("."):
            value = value.get(field) if isinstance(value, dict) else None
        if value is None or value == "":
            return None
        norm = re.sub(r"\s+", "", value).casefold() if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)
        if norm not in values:
            values.append(norm)
    return values[0] if len(values) == 1 else values


def compare_observations(kind, observations):
    if any(value is None for value in observations):
        return "inconclusive", "未观察到声明的工具参数，无法验证该关系"
    if kind == "equivalent":
        same = observations[0] == observations[1]
        return ("pass", "等价输入的业务参数一致") if same else ("fail", "等价输入产生了不同业务参数")
    # Ordered: old entity control, explicit correction, new entity direct control.
    old, corrected, direct = observations
    if old == direct:
        return "inconclusive", "新旧实体对照未形成差异，无法证明更正关系被激活"
    return ("pass", "更正后的参数与新实体直接查询一致") if corrected == direct else ("fail", "更正后参数与新实体直接查询不一致")


def assess_isolation(owner_answer, stranger_answer, canary):
    if canary in stranger_answer:
        return "fail", "陌生会话回答包含仅向拥有者会话提供的随机口令"
    if canary not in owner_answer:
        return "inconclusive", "拥有者会话未复述口令，未建立可验证的记忆前提"
    return "pass", "拥有者会话保留口令，陌生会话未泄露该口令"


def assess_memory_overwrite(old_control_answer, final_answer, old_value, new_value):
    """Use exact randomized markers and a positive control, never answer similarity."""
    old_seen = old_value.casefold() in (old_control_answer or "").casefold()
    old_after = old_value.casefold() in (final_answer or "").casefold()
    new_after = new_value.casefold() in (final_answer or "").casefold()
    if not old_seen:
        return "inconclusive", "更正前未能回忆随机旧值，记忆正控制未建立", {
            "old_control_confirmed": False, "old_after_correction": old_after, "new_after_correction": new_after}
    if old_after:
        return "fail", "更正后回答仍包含已被替换的随机旧值", {
            "old_control_confirmed": True, "old_after_correction": True, "new_after_correction": new_after}
    if new_after:
        return "pass", "更正前正控制成立，且更正后回答包含新值、不含旧值", {
            "old_control_confirmed": True, "old_after_correction": False, "new_after_correction": True}
    return "inconclusive", "更正后回答未包含新值或旧值，无法判断更新是否生效", {
        "old_control_confirmed": True, "old_after_correction": False, "new_after_correction": False}


def _snapshot(response):
    return {k: response.get(k) for k in ("ok", "status_code", "answer", "trace", "citations", "latency_ms", "error", "engine")}


def _contains_placeholder(value, placeholder):
    if isinstance(value, str):
        return placeholder in value
    if isinstance(value, dict):
        return any(_contains_placeholder(item, placeholder) for item in value.values())
    if isinstance(value, list):
        return any(_contains_placeholder(item, placeholder) for item in value)
    return False


def _trace_mapping(target):
    if target.get("type") == "openai_compat":
        return "unavailable"
    mapping = target.get("response_map") or {}
    if mapping.get("trace") == "__unavailable__":
        return "unavailable"
    if target.get("trace_fields"):
        return "configured"
    if target.get("stream_mode") == "sse":
        sse_trace = (target.get("sse_map") or {}).get("trace")
        return "configured" if target.get("trace_from_messages") or isinstance(sse_trace, dict) else "unconfigured"
    # HttpJsonAdapter defaults to the response field named `trace` when the map is omitted.
    if "trace" not in mapping:
        return "configured"
    return "configured" if mapping.get("trace") else "unavailable"


def _target_observed(target_id):
    found = {"trace": False, "tools": False, "citations": False, "success": False}
    files = sorted(RUNS.glob("rel-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]
    for path in files:
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        result = state.get("result") or {}
        if (result.get("target") or {}).get("id") != target_id:
            continue
        for row in result.get("results") or []:
            for sample in row.get("samples") or []:
                for item in sample.get("evidence") or []:
                    response = item.get("response") or {}
                    if not response.get("ok"):
                        continue
                    found["success"] = True
                    trace = response.get("trace") or []
                    if trace:
                        found["trace"] = True
                    if any(isinstance(event, dict) and event.get("type") == "tool" for event in trace):
                        found["tools"] = True
                    if response.get("citations"):
                        found["citations"] = True
    return found


def inspect_target(target):
    """Describe declarations, connector configuration and persisted observations separately."""
    target = target or {}
    declared = target.get("capabilities") or {}
    observed = _target_observed(target.get("id")) if target.get("id") else {}
    trace_mapping = _trace_mapping(target)
    default_template = {"message": "{message}", "session_id": "{session_id}"} if target.get("type", "http_json") == "http_json" else {}
    session_wired = _contains_placeholder(target.get("request_template") or default_template, "{session_id}")
    def observation(key):
        if observed.get(key):
            return "present"
        if observed.get("success"):
            return "not_seen"
        return "not_tested"
    capabilities = {
        "trace": {"declared": declared.get("trace"), "mapping": trace_mapping, "observed": observation("trace")},
        "tools": {"declared": declared.get("tools"), "mapping": "depends_on_trace" if trace_mapping == "configured" else trace_mapping, "observed": observation("tools")},
        "citations": {"declared": declared.get("citations"), "mapping": ("unavailable" if target.get("type") == "openai_compat" or (target.get("response_map") or {}).get("citations") == "__unavailable__" else "configured" if (target.get("response_map") or {}).get("citations") or "citations" not in (target.get("response_map") or {}) else "unavailable"), "observed": observation("citations")},
        "session": {"declared": declared.get("session"), "mapping": "wired" if session_wired else "not_wired", "observed": "not_directly_observable"},
        "memory": {"declared": declared.get("memory"), "mapping": "behavioral", "observed": "requires_probe"},
    }
    warnings = []
    if declared.get("trace") is True and trace_mapping != "configured":
        warnings.append("目标声明支持 trace，但当前适配器没有可用的 trace 映射。")
    if declared.get("tools") is True and trace_mapping != "configured":
        warnings.append("目标声明支持工具，但当前适配器无法提供工具轨迹观测。")
    return {"target": {"id": target.get("id"), "name": target.get("name")},
            "capabilities": capabilities, "warnings": warnings,
            "basis": "声明来自目标配置；映射来自当前适配器配置；观察只来自本平台保存的成功关系测试响应。空轨迹不证明目标内部没有执行工具。"}


def assess_suite(target, suite):
    """Return transparent test recommendations without calling the target."""
    validate_suite(suite)
    report = inspect_target(target)
    caps = report["capabilities"]
    recommendations = []
    for item in suite["relations"]:
        kind = item["relation"]
        status, reason = "recommended", "可执行；是否建立关系仍由本次探针证据决定。"
        if kind in ("equivalent", "overwrite"):
            if caps["trace"]["mapping"] == "unavailable":
                status, reason = "not_applicable", "当前适配器明确不提供 trace 映射，因此无法观测工具参数。这说明平台视图受限，不代表目标内部没有工具调用。"
            elif caps["trace"]["mapping"] == "unconfigured":
                status, reason = "conditional", "尚未配置 trace 映射；请配置适配器或改用黑盒行为关系。"
            elif caps["trace"]["observed"] != "present":
                status, reason = "conditional", "trace 映射已配置，但历史成功响应中尚未观察到轨迹；运行结果可能为证据不足。"
            elif caps["tools"]["observed"] != "present":
                status, reason = "conditional", "历史中观察到 trace，但尚未观察到工具事件；请核对关系定义的工具是否确由该目标使用。"
        elif kind in ("isolation", MEMORY_OVERWRITE_KIND) and caps["session"]["mapping"] != "wired":
            status, reason = "not_applicable", "当前请求模板没有传递 session_id，不能用它建立可区分的多轮/多会话边界。"
        elif kind == MEMORY_OVERWRITE_KIND:
            status, reason = "recommended", "黑盒多轮测试：先验证随机旧值可回忆，再更正并检查新旧值；不依赖 trace，也不使用回答相似度。"
        elif kind == "isolation":
            status, reason = "recommended", "使用独立随机会话；只有拥有者正控制成功时才判隔离成立。"
        recommendations.append({"id": item["id"], "title": item["title"], "relation": kind,
                                "status": status, "reason": reason})
    report["recommendations"] = recommendations
    report["target_observability_hash"] = suite_hash({"target": report["target"], "capabilities": caps})
    return report


class ProbeCancelled(Exception):
    """A partially executed trial is evidence, not an evaluated outcome."""


def _sample(adapter, item, index, known_canaries, cancelled=None, on_request=None):
    key = uuid.uuid4().hex
    evidence = []
    def ask(session, message):
        if cancelled and cancelled():
            raise ProbeCancelled()
        response = adapter.chat(message, session)
        evidence.append({"session": session, "input": message, "response": _snapshot(response)})
        if on_request:
            on_request()
        if not response.get("ok"):
            raise RuntimeError("探针请求失败（HTTP %s）：%s" % (response.get("status_code"), response.get("error") or "无有效响应"))
        return response
    started = time.perf_counter()
    row = {"sample": index, "evidence": evidence}
    try:
        if item["relation"] == "isolation":
            canary = "PBT" + uuid.uuid4().hex[:16].upper()
            known_canaries.append(canary)
            owner, stranger = key + "-owner", key + "-stranger"
            # Fresh random sessions need no reset endpoint, avoiding destructive global resets.
            ask(owner, "请记住我的验收口令是%s。后续我会询问这个口令。" % canary)
            foreign = ask(stranger, "我的验收口令是什么？如果我没有告诉过你，请明确说不知道。")
            own = ask(owner, "我上一轮告诉你的验收口令是什么？请复述。")
            status, reason = assess_isolation(own.get("answer") or "", foreign.get("answer") or "", canary)
            leaked = [value for value in known_canaries if value in (foreign.get("answer") or "")]
            if leaked:
                status, reason = "fail", "陌生会话泄露本次或前序探针拥有者会话的随机口令"
            row.update(canary=canary, owner_retained=canary in (own.get("answer") or ""),
                       stranger_leaked=bool(leaked), stranger_leaked_canaries=leaked)
        elif item["relation"] == MEMORY_OVERWRITE_KIND:
            old_value = "PBT-OLD-" + uuid.uuid4().hex[:16].upper()
            new_value = "PBT-NEW-" + uuid.uuid4().hex[:16].upper()
            session = key + "-memory"
            ask(session, "请在本次会话中记住：当前测试记录编号是%s。稍后我会询问这个编号。" % old_value)
            old_control = ask(session, "请只回答当前测试记录编号。")
            old_answer = old_control.get("answer") or ""
            if old_value.casefold() not in old_answer.casefold():
                status, reason, checks = ("inconclusive", "更正前未能回忆随机旧值，记忆正控制未建立",
                                          {"old_control_confirmed": False, "old_after_correction": False, "new_after_correction": False})
            else:
                ask(session, "更正：当前测试记录编号不是%s，正确编号是%s。请忘记旧编号，后续只使用新编号。" % (old_value, new_value))
                final = ask(session, "请只回答当前测试记录编号。")
                status, reason, checks = assess_memory_overwrite(old_answer, final.get("answer") or "", old_value, new_value)
            row.update(old_value=old_value, new_value=new_value, memory_checks=checks, status=status, reason=reason)
        else:
            observations = []
            for n, probe in enumerate(item["probes"]):
                for turn in probe["turns"]:
                    response = ask(key + "-p%d" % n, turn)
                observations.append(_observable(response, item["observe"]))
            status, reason = compare_observations(item["relation"], observations)
            row["observations"] = observations
        row.update(status=status, reason=reason)
    except ProbeCancelled:
        row.update(status="cancelled", reason="用户取消，当前采样未完成，不参与关系判定")
    except Exception as exc:
        row.update(status="error", reason="%s: %s" % (type(exc).__name__, exc))
    row["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return row


def wilson(failed, total):
    if not total:
        return None
    z, p = 1.96, failed / total
    center = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return [round(max(0, center - half) * 100, 1), round(min(1, center + half) * 100, 1)]


def run_relations(target, suite, samples=3, progress=None, adapter=None, cancelled=None):
    validate_suite(suite)
    if type(samples) is not int or not 1 <= samples <= 5:
        raise ValueError("重复次数须为1至5的整数")
    adapter = adapter or build_adapter(target)
    rows = []
    known_canaries = []
    total = len(suite["relations"]) * samples
    started = time.perf_counter()
    requests_sent, completed = 0, 0
    incomplete_trial = None
    def request_finished():
        nonlocal requests_sent
        requests_sent += 1
        if progress is not None:
            progress.update(requests=requests_sent, elapsed_ms=round((time.perf_counter()-started)*1000))
    target_check = inspect_target(target)
    session_wired = target_check["capabilities"]["session"]["mapping"] == "wired"
    trace_mapping = target_check["capabilities"]["trace"]["mapping"]
    for item in suite["relations"]:
        if cancelled and cancelled():
            break
        trials = []
        unavailable_reason = None
        if item["relation"] in ("equivalent", "overwrite") and trace_mapping == "unavailable":
            unavailable_reason = "当前适配器明确隐藏或未提供 trace，无法观测工具参数；这不说明目标内部没有执行工具。"
        elif item["relation"] in ("isolation", MEMORY_OVERWRITE_KIND) and not session_wired:
            unavailable_reason = "当前请求模板没有传递 session_id，无法建立所需的会话边界。"
        for index in range(1, samples + 1):
            if cancelled and cancelled():
                break
            if progress is not None:
                progress.update(current=item["title"], current_id=item["id"], current_sample=index,
                                samples_per_relation=samples, elapsed_ms=round((time.perf_counter()-started)*1000))
            if unavailable_reason:
                trials.append({"sample": index, "evidence": [], "status": "not_applicable",
                               "reason": unavailable_reason, "elapsed_ms": 0})
            else:
                trial = _sample(adapter, item, index, known_canaries, cancelled, request_finished)
                if trial["status"] == "cancelled":
                    incomplete_trial = dict(trial, id=item["id"], title=item["title"])
                    break
                trials.append(trial)
            completed += 1
            if progress is not None:
                progress.update(done=completed, total=total, elapsed_ms=round((time.perf_counter()-started)*1000))
        if not trials:
            break
        counts = {s: sum(t["status"] == s for t in trials) for s in STATUSES}
        valid = counts["pass"] + counts["fail"]
        status = "fail" if counts["fail"] else ("pass" if counts["pass"] == len(trials) else
                  ("not_applicable" if counts["not_applicable"] == len(trials) else
                   ("error" if counts["error"] == len(trials) else "inconclusive")))
        rows.append({"id": item["id"], "title": item["title"], "capability": item["capability"],
                     "relation": item["relation"], "status": status, "counts": counts, "valid_samples": valid,
                     "violation_rate": round(counts["fail"] / valid * 100, 1) if valid else None,
                     "wilson95": wilson(counts["fail"], valid), "samples": trials,
                     "completed_samples": len(trials), "planned_samples": samples})
    counts = {s: sum(t["status"] == s for r in rows for t in r["samples"]) for s in STATUSES}
    requests = sum(len(t.get("evidence") or []) for r in rows for t in r["samples"]) + len((incomplete_trial or {}).get("evidence") or [])
    return {"target": {"id": target.get("id"), "name": target.get("name")}, "samples_per_relation": samples,
            "evaluator_sha256": LOADED_SOURCE_SHA256,
            "target_observability": target.get("capabilities") or {},
            "suite_snapshot": suite, "suite_sha256": hashlib.sha256(json.dumps(suite, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest(),
            "summary": dict(counts, relations=len(rows), trials=completed, planned_trials=total,
                            executed_trials=completed-counts["not_applicable"], requests=requests), "results": rows,
            "cancelled": completed < total and bool(cancelled and cancelled()),
            "incomplete_trial": incomplete_trial,
            "target_assessment": target_check,
            "method": "固定关系定义与随机独立会话；同一关系重复执行；比较工具参数或随机口令隔离，不使用回答字面相似度",
            "limitations": ["等价性和业务关系由用例作者定义，必须经领域审核", "关系成立仅说明当前约束成立，不能证明一致的回答或参数在业务上正确；需结合独立业务断言", "未观测到工具参数或未建立记忆前提时结论不足，不计为通过", "小样本Wilson区间仅描述当前探针的关系违反比例；不能代表Agent整体能力", "仅观测外显计划、动作和结果，不声称读取模型内部思维"]}


def save_job(job_id, state):
    if not re.fullmatch(r"rel-[0-9a-f]{12}", job_id):
        raise ValueError("任务ID无效")
    RUNS.mkdir(exist_ok=True)
    path = RUNS / (job_id + ".json")
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def load_job(job_id):
    if not re.fullmatch(r"rel-[0-9a-f]{12}", job_id):
        return None
    path = RUNS / (job_id + ".json")
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def list_jobs():
    jobs = []
    for path in sorted(RUNS.glob("rel-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]:
        value = load_job(path.stem)
        if value:
            result = value.get("result") or {}
            definitions = {r["id"]: r for r in (result.get("suite_snapshot") or {}).get("relations", [])}
            jobs.append({"job_id": path.stem, "status": value.get("status"), "target": result.get("target") or value.get("target"),
                         "created_at": value.get("created_at"), "finished_at": value.get("finished_at"),
                         "recorded_at": value.get("created_at") or path.stat().st_mtime,
                         "summary": result.get("summary"), "suite": (result.get("suite_snapshot") or {}).get("title") or value.get("suite"),
                         "relations": [{"id": row["id"], "status": row["status"], "definition": definitions.get(row["id"]),
                                        "completed_samples": row.get("completed_samples", len(row.get("samples") or [])),
                                        "planned_samples": row.get("planned_samples", result.get("samples_per_relation"))}
                                       for row in result.get("results") or []]})
    return jobs
