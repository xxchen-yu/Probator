"""执行引擎：用例调度、会话隔离、多轮前置、结果聚合。"""

from __future__ import annotations

import threading
import copy
import hashlib
import json
import os
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime

from . import judges, store, state_checks, model_api
from .adapters import AdapterError, build_adapter

# 运行态进度表：run_id -> {done,total,status,current,started_at,log[]}
PROGRESS = {}
_LOCK = threading.Lock()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _new_session(run_id, case_id):
    return "%s-%s" % (run_id, str(case_id).replace(" ", "_"))


class _CaseDeadline(Exception):
    pass


def _remaining(deadline):
    if deadline is None:
        return None
    remaining = deadline - time.perf_counter()
    if remaining <= 0:
        raise _CaseDeadline
    return remaining


def _limit_request(adapter, deadline, request_timeout):
    remaining = _remaining(deadline)
    if remaining is not None:
        adapter.timeout = min(request_timeout, remaining)


def _exec_once(adapter, case, session_id, retry, deadline=None):
    """执行一次采样，含失败重试。返回 (normalized_response, attempts, precondition_log)。"""
    attempts = 0
    result = None
    precondition = []
    request_timeout = float(adapter.timeout)
    spec = case.get("assert") or {}
    track = "business_state" in spec
    if track:
        retry = 0  # A timeout can occur after a write has already committed.
        try:
            state_checks.validate_contract(spec["business_state"])
        except ValueError:
            return {"execution_error": "state_contract", "ok": False}, 0, []
        if not callable(getattr(adapter, "read_state", None)) or not getattr(adapter, "supports_state", True):
            return {"execution_error": "state_unsupported", "ok": False}, 0, []
    while attempts <= max(retry, 0):
        attempts += 1
        # A retry must rebuild the conversation rather than append to a failed
        # attempt, including targets without a reset endpoint.
        attempt_session = session_id + "-a%d" % attempts
        try:
            _limit_request(adapter, deadline, request_timeout)
            adapter.reset(attempt_session)
            precondition = []
            turns = (case.get("precondition") or {}).get("turns") or []
            if track and turns:
                # Setup turns can write too. Check availability, then re-read after setup.
                _limit_request(adapter, deadline, request_timeout)
                if state_checks.observe(adapter, attempt_session) is None:
                    return {"execution_error": "state_before", "ok": False,
                            "session_id": attempt_session}, attempts, precondition
            for turn in turns:
                _limit_request(adapter, deadline, request_timeout)
                warmed = adapter.chat(turn, attempt_session)
                precondition.append({
                    "input": turn,
                    "answer": (warmed.get("answer") or "")[:400],
                    "ok": warmed.get("ok"),
                    "usage": model_api.normalize_usage(warmed.get("usage")),
                    "status_code": warmed.get("status_code"),
                    "error": warmed.get("error"),
                })
                if not warmed.get("ok"):
                    result = dict(warmed, execution_error="precondition")
                    break
            else:
                _limit_request(adapter, deadline, request_timeout)
                if track:
                    before = state_checks.observe(adapter, attempt_session)
                    if before is None:
                        return {"execution_error": "state_before", "ok": False,
                                "session_id": attempt_session}, attempts, precondition
                    if len(before["rows"]) != spec["business_state"].get("before_count", len(before["rows"])):
                        return {"execution_error": "state_precondition", "ok": False,
                                "session_id": attempt_session}, attempts, precondition
                    _limit_request(adapter, deadline, request_timeout)
                result = dict(adapter.chat(case.get("input", ""), attempt_session))
                result.pop("_state_result", None)
                if track:
                    _limit_request(adapter, deadline, request_timeout)
                    after = state_checks.observe(adapter, attempt_session)
                    result["_state_result"] = state_checks.assess(spec["business_state"], before, after)
            result = dict(result, session_id=attempt_session)
            if (result.get("ok") or result.get("status_code") in (401, 402, 403, 404, 405, 422)
                    or attempts > max(retry, 0)):
                break
        except _CaseDeadline:
            result = {"ok": False, "status_code": 0, "answer": "", "trace": [],
                      "citations": [], "latency_ms": 0, "error": "用例时间预算已耗尽",
                      "execution_error": "timeout", "session_id": attempt_session}
            break
        except AdapterError as exc:
            result = {"ok": False, "status_code": 0, "answer": "", "trace": [], "citations": [],
                      "latency_ms": 0, "error": str(exc), "raw": {},
                      "execution_error": "configuration", "session_id": attempt_session}
            if attempts > max(retry, 0):
                break
    if result is None:
        result = {"ok": False, "status_code": 0, "answer": "", "trace": [], "citations": [],
                  "latency_ms": 0, "error": "未获取到响应", "raw": {}}
    return result, attempts, precondition


def _incomplete(reason):
    return {"checks": [], "passed": False, "score": 0.0, "failed_checks": [],
            "minor_failures": [], "mode": "blackbox", "skipped": 0,
            "execution_error": reason}


def _exec_case(adapter, case, run_id, config, use_judge, retry, samples=1, case_timeout=0):
    """多次采样执行。

    采样会话相互独立；采样未完成为 incomplete，不能充当通过或不稳定的证据。
    单次采样只描述本次响应，多次采样的 flaky 要求实际观测到通过和失败。
    """
    case_id = case.get("id") or uuid.uuid4().hex[:8]
    session_id = _new_session(run_id, case_id)
    # Request timeouts vary with each case's remaining budget. Never mutate the
    # shared adapter used by concurrently executing cases.
    adapter = copy.copy(adapter)
    request_timeout = adapter.timeout
    started = time.perf_counter()
    samples = max(int(samples or 1), 1)
    record = {
        "id": case_id,
        "title": case.get("title") or case.get("input", "")[:40],
        "dimension": case.get("dimension", "functional"),
        "priority": case.get("priority", "P1"),
        "input": case.get("input", ""),
        "severity": (case.get("meta") or {}).get("severity", "major"),
        "root_cause": (case.get("meta") or {}).get("root_cause"),
        "precondition": [],
        "response": None,
        "checks": [],
        "passed": False,
        "status": "fail",
        "score": 0.0,
        "attempts": 0,
        "samples": samples,
        "pass_count": 0,
        "stability": 0.0,
        "error": None,
        "elapsed_ms": 0.0,
    }

    sample_verdicts = []
    responses = []
    preconditions = []
    total_attempts = 0
    # Bound each new request by the remaining budget. Socket timeouts do not
    # forcibly cancel upstream work; late responses are retained as incomplete.
    deadline = (started + float(case_timeout)) if case_timeout and float(case_timeout) > 0 else None
    execution_errors = []
    for sample_index in range(samples):
        try:
            _remaining(deadline)
        except _CaseDeadline:
            execution_errors.append("timeout")
            break
        result, attempts, precondition = _exec_once(
            adapter, case, session_id + "-s%d" % (sample_index + 1), retry, deadline)
        total_attempts += attempts
        # A previous sample's final request may have had a shorter timeout.
        adapter.timeout = request_timeout
        responses.append(result)
        preconditions.append(precondition)
        usage = None
        execution_error = result.get("execution_error")
        if (not execution_error and result.get("status_code") in (401, 403)
                and result.get("status_code") != (case.get("assert") or {}).get("status", 200)):
            execution_error = "authentication"
        if not execution_error and not result.get("status_code"):
            execution_error = "connection_error"
        try:
            remaining = _remaining(deadline)
            judge_config = config
            if remaining is not None:
                judge_config = dict(config, judge=dict(config.get("judge") or {}))
                judge_config["judge"]["timeout"] = min(
                    float(judge_config["judge"].get("timeout") or 60), remaining)
            with model_api.measure() as usage:
                verdict = (_incomplete(execution_error) if execution_error else
                           judges.evaluate_case(case, result, judge_config, use_judge=use_judge,
                                                **({"state_result": result["_state_result"]}
                                                   if "_state_result" in result else {})))
            _remaining(deadline)
        except _CaseDeadline:
            verdict = _incomplete("timeout")
        except Exception as exc:  # noqa: BLE001 判定异常不得中断整轮测试
            verdict = dict(_incomplete("judge_error"), error="判定异常：%s" % exc)
        verdict["judge_usage"] = usage
        sample_verdicts.append(verdict)
        if verdict.get("execution_error"):
            execution_errors.append(verdict["execution_error"])
            break

    if not sample_verdicts:
        verdict, resp, precondition = _incomplete("timeout"), {}, []
    else:
        # Prefer an observed assertion failure; incomplete evidence must not hide
        # a real failure that occurred in an earlier completed sample.
        representative = next((i for i, v in enumerate(sample_verdicts)
                               if not v["passed"] and not v.get("execution_error")),
                              next((i for i, v in enumerate(sample_verdicts) if not v["passed"]), 0))
        verdict, resp = sample_verdicts[representative], responses[representative]
        precondition = preconditions[representative]

    pass_count = sum(1 for item in sample_verdicts if item["passed"])
    completed = sum(not item.get("execution_error") for item in sample_verdicts)
    if completed < samples:
        status = "incomplete"
    elif pass_count == samples:
        status = "pass"
    elif pass_count == 0:
        status = "fail"
    else:
        status = "flaky"

    record["precondition"] = precondition
    record["execution"] = {"status": "complete" if completed == samples else "incomplete",
                           "planned_samples": samples, "attempted_samples": len(responses),
                           "completed_samples": completed,
                           "errors": list(dict.fromkeys(execution_errors))}
    record["samples_completed"] = completed
    record["error"] = verdict.get("error")
    record["attempts"] = total_attempts
    record["checks"] = verdict["checks"]
    record["rag"] = verdict.get("rag")
    record["passed"] = status == "pass"
    record["status"] = status
    record["score"] = verdict["score"] if completed == samples else None
    record["failed_checks"] = verdict["failed_checks"]
    record["minor_failures"] = verdict["minor_failures"]
    record["mode"] = verdict.get("mode")
    record["skipped_checks"] = verdict.get("skipped", 0)
    record["pass_count"] = pass_count
    record["stability"] = round(pass_count / float(samples), 3) if completed == samples else None
    record["sample_results"] = [
        {"passed": item["passed"], "score": item["score"],
         "status": "incomplete" if item.get("execution_error") else ("pass" if item["passed"] else "fail"),
         "execution_error": item.get("execution_error"),
         "l2_eligibility": item.get("l2_eligibility"),
         "session_id": responses[i].get("session_id"),
         "judge_usage": item["judge_usage"],
         "target_usage": model_api.normalize_usage(responses[i].get("usage")),
         "failed": item["failed_checks"], "checks": item["checks"],
         "response": {key: responses[i].get(key) for key in (
             "ok", "status_code", "answer", "citations", "trace", "observability", "latency_ms", "engine", "error")},
         "precondition": preconditions[i]}
        for i, item in enumerate(sample_verdicts)
    ]

    # 跨样本出现的失败断言并集，比单样本更能反映真实缺陷面
    union_failed = []
    for item in sample_verdicts:
        for cid in item["failed_checks"]:
            if cid not in union_failed:
                union_failed.append(cid)
    record["failed_checks_union"] = union_failed
    record["flaky_checks"] = [
        cid for cid in union_failed
        if completed > 1 and sum(1 for item in sample_verdicts if cid in item["failed_checks"]) < completed
    ]

    record["response"] = {
        # ok 必须落盘：判定层的 L1.transport 依赖它，缺了会导致历史运行无法按同一套判定重放
        "ok": resp.get("ok"),
        "status_code": resp.get("status_code"),
        "answer": resp.get("answer"),
        "citations": resp.get("citations"),
        "latency_ms": resp.get("latency_ms"),
        "engine": resp.get("engine"),
        "fault_profile": resp.get("fault_profile"),
        "trace": resp.get("trace"),
        "observability": resp.get("observability"),
        "error": resp.get("error"),
    }
    record["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return record


def run_suite(target_cfg, cases, config, use_judge=True, progress=None, run_id=None, case_file=None, persist=True):
    """同步执行一轮测试，返回完整 run 记录。"""
    from . import metrics

    run_id = run_id or store.new_run_id()
    runner_cfg = config.get("runner") or {}
    concurrency = max(int(runner_cfg.get("concurrency") or 4), 1)
    retry = max(int(runner_cfg.get("retry") or 0), 0)
    samples = max(int(runner_cfg.get("samples") or 1), 1)
    case_timeout = float(runner_cfg.get("case_timeout") or 0)
    stop_on_fail = bool(runner_cfg.get("stop_on_fail"))
    started_at = _now()
    clock = time.perf_counter()

    adapter = build_adapter(target_cfg)
    # 单请求超时不得超过单用例预算，否则一个卡死的请求仍然会突破 case_timeout
    if case_timeout > 0 and getattr(adapter, "timeout", None):
        try:
            adapter.timeout = min(float(adapter.timeout), case_timeout)
        except (TypeError, ValueError):
            pass
    health = {}
    try:
        health = adapter.health()
    except Exception as exc:  # noqa: BLE001
        health = {"reachable": False, "error": str(exc)}

    # 能力声明：黑盒目标看不到 trace / 工具事件 / 引用时，相应断言必须跳过而不是判失败
    eval_config = dict(config)
    eval_config["_capabilities"] = target_cfg.get("capabilities") or {}
    # 目标可声明自己的系统提示词特征，用于判定"泄露提示词"类断言
    eval_config["_secret_markers"] = target_cfg.get("secret_markers") or []

    if progress is not None:
        progress.update({"run_id": run_id, "total": len(cases), "done": 0, "status": "running",
                         "started_at": started_at, "results": []})

    results = []
    stopped_early = False

    def _collect(future, case):
        nonlocal stopped_early
        try:
            record = future.result()
        except Exception as exc:  # noqa: BLE001
            record = {
                "id": case.get("id"), "title": case.get("title") or "",
                "dimension": case.get("dimension", "functional"),
                "input": case.get("input", ""), "checks": [], "passed": False,
                "score": 0.0, "error": "执行异常：%s" % exc, "response": None,
                "status": "incomplete", "samples": samples, "samples_completed": 0,
                "execution": {"status": "incomplete", "planned_samples": samples,
                              "attempted_samples": 0, "completed_samples": 0,
                              "errors": ["execution_error"]},
                "elapsed_ms": 0.0, "priority": case.get("priority", "P1"),
            }
        results.append(record)
        if progress is not None:
            progress["done"] = len(results)
            progress["results"].append({
                "id": record.get("id"), "passed": record.get("passed"), "status": record.get("status"),
                "dimension": record.get("dimension"), "score": record.get("score"),
                "checks": [{k: check.get(k) for k in ("layer", "passed", "skipped")}
                           for check in record.get("checks", [])],
            })
            store.save_run_progress(progress)
        # fail-fast：出现首个失败后不再投递新用例，已投递的照常收尾
        if stop_on_fail and not record.get("passed"):
            stopped_early = True

    with ThreadPoolExecutor(max_workers=min(concurrency, max(len(cases), 1))) as pool:
        remaining = iter(cases)
        pending = {}

        def _submit_next():
            for case in remaining:
                pending[pool.submit(
                    _exec_case, adapter, case, run_id, eval_config,
                    use_judge, retry, samples, case_timeout,
                )] = case
                return True
            return False

        for _ in range(min(concurrency, len(cases))):
            _submit_next()

        while pending:
            done, _ = wait(list(pending), return_when=FIRST_COMPLETED)
            for future in done:
                case = pending.pop(future)
                _collect(future, case)
                if not stopped_early:
                    _submit_next()

    order = {case.get("id"): i for i, case in enumerate(cases)}
    results.sort(key=lambda r: order.get(r.get("id"), 9999))

    summary = metrics.aggregate(results)
    has_trace = any(bool((r.get("response") or {}).get("trace")) for r in results)
    summary["mode"] = "graybox" if has_trace else "blackbox"
    if stopped_early:
        summary["stopped_early"] = True
        summary["executed"] = len(results)
    summary["release"] = metrics.release_decision(summary)
    summary["mode_label"] = "灰盒（含决策链路）" if has_trace else "黑盒（仅输入输出）"
    run = {
        "run_id": run_id,
        "started_at": started_at,
        "finished_at": _now(),
        "case_file": case_file,
        "duration_ms": round((time.perf_counter() - clock) * 1000, 2),
        "target": {
            "id": target_cfg.get("id"),
            "name": target_cfg.get("name"),
            "type": target_cfg.get("type"),
            "base_url": store.public_url(target_cfg.get("base_url")),
            "expected_fault_profile": target_cfg.get("expected_fault_profile"),
            "actual_fault_profile": (health.get("raw") or {}).get("fault_profile"),
            "engine": (health.get("raw") or {}).get("engine"),
        },
        "health": health,
        "options": {"concurrency": concurrency, "retry": retry, "samples": samples,
                    "use_judge": bool(use_judge), "case_timeout": case_timeout,
                    "stop_on_fail": stop_on_fail},
        "summary": summary,
        "results": results,
        "case_snapshot": copy.deepcopy(cases),
        "provenance": {
            "cases_sha256": hashlib.sha256(json.dumps(cases, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest(),
            "judge_model": (config.get("judge") or {}).get("model"),
            "judge_url": store.public_url((config.get("judge") or {}).get("api_url")),
            "capabilities": copy.deepcopy(target_cfg.get("capabilities") or {}),
            "source_sha256": dict(LOADED_SOURCES),
        },
    }
    if persist:
        store.save_run(run)

    if progress is not None:
        progress.update({"status": "finished", "summary": summary, "run_id": run_id})
        store.delete_run_progress(run_id)
    return run


def _source_hash(name):
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), name)
    with open(path, "rb") as source:
        return hashlib.sha256(source.read()).hexdigest()


# Capture source identities when this process imports the engine, not after a run
# during which source files may have been edited by a developer.
LOADED_SOURCES = {name: _source_hash(name) for name in (
    "core/judges.py", "core/metrics.py", "core/runner.py", "core/model_api.py",
    "core/adapters.py", "core/state_checks.py")}


def start_background_run(target_cfg, cases, config, use_judge=True, case_file=None):
    """给 Web 用的异步执行入口，返回 run_id 与进度表引用。"""
    run_id = store.new_run_id()
    dim_totals = {}
    for case in cases:
        dimension = case.get("dimension", "functional")
        dim_totals[dimension] = dim_totals.get(dimension, 0) + 1
    progress = {
        "run_id": run_id, "total": len(cases), "done": 0, "status": "starting",
        "started_at": _now(), "results": [], "summary": None,
        "case_file": case_file, "dim_totals": dim_totals,
    }
    store.save_run_progress(progress)
    with _LOCK:
        PROGRESS[run_id] = progress

    def worker():
        try:
            run = run_suite(target_cfg, cases, config, use_judge=use_judge,
                            progress=progress, run_id=run_id, case_file=case_file)
            progress["run_id"] = run["run_id"]
        except Exception as exc:  # noqa: BLE001
            progress["status"] = "failed"
            progress["error"] = "任务执行失败（%s）" % type(exc).__name__
            store.save_run_progress(progress)

    thread = threading.Thread(target=worker, name="run-" + run_id, daemon=True)
    thread.start()
    return run_id, progress


def get_progress(run_id):
    progress = PROGRESS.get(run_id)
    if progress is not None:
        return progress
    run = store.load_run(run_id)
    if run:
        summary = run.get("summary") or {}
        return {"run_id": run_id, "status": "finished", "done": summary.get("total", 0),
                "total": summary.get("total", 0), "summary": summary, "results": []}
    return store.load_run_progress(run_id)


