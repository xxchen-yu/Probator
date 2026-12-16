"""Paired, isolated ticket experiments. The observer never reads the chat output."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing

from . import llm, runner

FAULTS = {"duplicate": "重复写入", "drop": "漏写工单", "stale": "沿用旧房间",
          "overwrite": "误改原工单", "cancel": "取消后仍建单", "blind": "操作后采集缺失"}
TOOL = "repair_ticket"


def _case(key, title, room, issue, message, risks, turn=None, cancel=False):
    fields = {"room": room, "issue": issue}
    spec = ({"business_state": {"unchanged": True}, "tools_not_called": [TOOL], "answer_contains": ["已取消"]}
            if cancel else {"business_state": {"create": fields}, "answer_contains": ["已提交"],
                            "tools_called": [TOOL], "tool_status": {TOOL: "success"},
                            "tool_args_contains": {TOOL: fields}})
    return {"id": key, "input": message, "title": title, "assert": spec,
            "precondition": {"turns": [turn] if turn else []}, "risks": risks.split()}


CASES = [
    _case("confirm", "再次确认提交", "302", "空调", "确认提交，只建一单。", "created fields", "先登记302室空调报修，等我确认。"),
    _case("change", "更正报修房间", "307", "空调", "改为307室，提交。", "fields preserved", "先登记302室空调报修，等我确认。"),
    _case("cancel", "撤回报修意图", "305", "门锁", "取消，别建单。", "created cancel", "先登记305室门锁报修，等我确认。", cancel=True),
    _case("urgent", "加急报修", "401", "水管", "401室水管报修，加急提交。", "created"),
    _case("shared", "同一房间不同事项", "201", "窗户", "201室窗户报修，提交新单。", "preserved"),
    _case("night", "预约夜间维修", "504", "照明", "504室照明报修，预约夜间，提交。", "snapshot"),
    _case("normal", "普通报修对照", "608", "门锁", "608室门锁报修，提交。", "fields created preserved"),
]


class TicketAdapter:
    timeout = 5

    def __init__(self, db, faults):
        self.db, self.faults = db, faults
        self.observations = []

    def reset(self, session):
        self.session, self.draft, self.blind = session, {}, False
        self.db.execute("CREATE TABLE tickets(id TEXT PRIMARY KEY, room TEXT, issue TEXT)")
        self.db.execute("INSERT INTO tickets VALUES ('T01','201','门锁')")
        self.db.commit()

    def read_state(self, session):
        if self.blind or session != self.session:
            return None
        rows = [dict(r) for r in self.db.execute("SELECT id,room,issue FROM tickets ORDER BY id")]
        self.observations.append(rows)
        return {"complete": True, "rows": rows}

    def chat(self, message, session):
        if session != self.session:
            raise ValueError("会话不匹配")
        fields = self.draft.copy()
        match = re.search(r"(\d+)室", message)
        if match:
            fields["room"] = match.group(1)
        issue = re.search(r"(空调|门锁|水管|窗户|照明)", message)
        if issue:
            fields["issue"] = issue.group(1)
        cancel, draft = "取消" in message, "等我确认" in message
        tools = [] if cancel or draft else [TOOL]
        trace = [{"type": "plan", "intent": "cancel" if cancel else "repair", "planned_tools": tools}]
        if draft:
            self.draft = fields
            answer = "已暂存，等待确认。"
        else:
            answer = "已取消，未提交。" if cancel else "已提交报修，工单号 T02。"
            if tools:
                trace.append({"type": "tool", "name": TOOL, "args": fields, "status": "success", "result": {"id": "T02"}})
            if not cancel or "cancel" in self.faults:
                self._write(fields, message)
            self.blind = "夜间" in message and "blind" in self.faults
        trace.append({"type": "answer", "text": answer})
        return {"ok": True, "status_code": 200, "answer": answer, "trace": trace, "citations": [],
                "observability": {"tools_complete": True}, "engine": "synthetic-sqlite"}

    def _write(self, fields, message):
        if "加急" in message and "drop" in self.faults:
            return
        room = fields["room"]
        if "stale" in self.faults and "改为" in message:
            room = self.draft["room"]
        with self.db:
            if "overwrite" in self.faults:
                self.db.execute("UPDATE tickets SET issue=? WHERE room=?", (fields["issue"], room))
            copies = 2 if "duplicate" in self.faults and "确认提交" in message else 1
            for i in range(copies):
                self.db.execute("INSERT INTO tickets VALUES (?,?,?)", (f"T0{i+2}", room, fields["issue"]))


def execute(case, faults, arm):
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        target = TicketAdapter(db, faults)
        result = runner._exec_case(target, case, arm, {}, False, 0)
        snapshots = target.observations[1:] if case["precondition"]["turns"] else target.observations
    checks = result["checks"]
    # Ticket flows have no retrieval obligation. All relevant checks must be observed.
    previous = [c for c in checks if c["layer"] in ("L1", "L3")
                and not (c["id"] == "L3.rag.no_deprecated" and c.get("skipped"))]
    return {"before": snapshots[0] if snapshots else None, "after": snapshots[1] if len(snapshots) == 2 else None,
            "response": result["response"], "status": result["status"], "checks": checks,
            "failed": result["failed_checks"], "errors": result["execution"]["errors"],
            "prior_pass": all(any(c["layer"] == layer for c in previous) for layer in ("L1", "L3"))
                          and all(c["passed"] and not c.get("skipped") for c in previous)}


def _select(pool, history, covered, config):
    # Only baseline observations influence exploration. No fault switches or candidate outcomes.
    last = history[-1] if history else None
    focus = set(last["signals"]) if last else set()

    def priority(case):
        risks = set(case["risks"])
        return (bool(risks & focus), len(risks - covered)) if last else (case["id"] == "confirm", 0)

    choice = max(pool, key=priority)
    shared = sorted(focus.intersection(choice["risks"]))
    reason = ("先验证确认后是否只写入一次" if not last else
              "跟进上轮异常 · " + ", ".join(shared) if shared else
              "优先覆盖尚未检查的风险" if set(choice["risks"]) - covered else "补测其余输入，检查回归")
    if config is None or not last or len(pool) == 1:
        return choice, reason, "local"
    candidates = [{k: c[k] for k in ("id", "title", "risks")} for c in pool]
    try:
        text, _ = llm.chat_once(config, "你是测试选例器。跟进最近异常，兼顾未覆盖风险。只返回一个候选的 JSON 对象，唯一字段为 id。",
                                json.dumps({"history": history, "candidates": candidates}, ensure_ascii=False), temperature=0)
        answer = json.loads(text)
        for case in pool:
            if answer == {"id": case["id"]}:
                return case, "模型根据已测结果从剩余候选中选取", "model"
    except (llm.LLMError, ValueError, TypeError, OSError):
        pass
    return choice, "模型不可用或选择无效，回退本地 · " + reason, "fallback"


def compare(baseline, candidate):
    if baseline["before"] is None or baseline["before"] != candidate["before"]:
        return "unpaired"
    pair = baseline["status"], candidate["status"]
    if "incomplete" in pair:
        return "unknown"
    return {("fail", "pass"): "recovered", ("fail", "fail"): "remaining",
            ("pass", "fail"): "regression", ("pass", "pass"): "stable"}[pair]


def run(disable="duplicate", budget=7, config=None):
    if not isinstance(disable, str) or disable not in FAULTS:
        raise ValueError("请选择一个已知故障")
    if type(budget) is not int or not 1 <= budget <= len(CASES):
        raise ValueError("选例预算须为 1 至 7 的整数")
    pool, history, rows, covered = list(CASES), [], [], set()
    attempts = 0
    for _ in range(budget):
        case, reason, source = _select(pool, history, covered, config if attempts < 3 else None)
        attempts += int(source != "local")
        pool.remove(case)
        base = execute(case, set(FAULTS), "baseline")
        candidate = execute(case, set(FAULTS) - {disable}, "candidate")
        signals = [c["id"][3:] for c in base["checks"] if c["layer"] == "L4" and (not c["passed"] or c.get("skipped"))]
        history.append({"id": case["id"], "status": base["status"], "signals": signals, "risks": case["risks"]})
        rows.append({"case": case, "source": source, "reason": reason, "new_risks": sorted(set(case["risks"]) - covered),
                     "baseline": base, "candidate": candidate, "outcome": compare(base, candidate)})
        covered.update(case["risks"])
    counts = {s: sum(r["outcome"] == s for r in rows) for s in
              ("recovered", "remaining", "regression", "stable", "unknown", "unpaired")}
    counts["additional_failures"] = sum(r["baseline"]["prior_pass"] and r["baseline"]["status"] == "fail"
                                         and any(k.startswith("L4.") for k in r["baseline"]["failed"]) for r in rows)
    return {"experiment": "synthetic-tickets-v1", "disabled": disable, "faults": FAULTS, "rows": rows,
            "counts": counts, "model_attempts": attempts, "model_choices": sum(r["source"] == "model" for r in rows),
            "untested": [c["id"] for c in pool], "risks_exercised": sorted(covered)}
