"""失败用例最小化：把一条失败用例缩到「仍然失败」的最短输入。

报告里最有用的不是一段 800 字长文，而是「一句话就能复现」。
这里用 delta debugging 的简化版：按句/分句切分输入，逐个尝试删除，
只要删除后仍然在**同一组失败断言**上失败，就保留这次删除，直到删不动为止。

不做的事：不改断言、不改前置轮、不猜根因——只负责把输入缩到最小可复现。
"""

from __future__ import annotations

import re
import uuid

from . import judges
from .adapters import build_adapter

# 句末标点、分号、换行都视为切分点；逗号不切，避免把一句话拆成语义碎片
SPLIT_RE = re.compile(r"(?<=[。！？；;!?\n])")
COMMA_RE = re.compile(r"(?<=[，,；;])")


def split_segments(text):
    """把输入切成可独立删除的最小片段。

    先按句切；单句仍然很长时再按逗号/分号切，否则长句里面塞的无关内容删不掉。
    """
    raw = str(text or "")
    parts = [item.strip() for item in SPLIT_RE.split(raw) if item and item.strip()]
    segments = []
    for part in parts or [raw]:
        if len(part) > 40:
            segments.extend(item.strip() for item in COMMA_RE.split(part) if item and item.strip())
        else:
            segments.append(part)
    return segments or [raw]


def _eval(text, case, adapter, config, session_id):
    """跑一次候选输入，返回 (failed_check_ids, tool_sequence, response)。"""
    adapter.reset(session_id)
    for turn in (case.get("precondition") or {}).get("turns") or []:
        adapter.chat(turn, session_id)
    response = adapter.chat(text, session_id)
    verdict = judges.evaluate_case(case, response, config, use_judge=False)
    failed = [item["id"] for item in verdict.get("checks") or [] if not item.get("passed")]
    tools = [
        item.get("name") for item in (response.get("trace") or [])
        if item.get("type") == "tool"
    ]
    return failed, tuple(tools), response


def minimize(case, target_cfg, config, max_runs=40):
    """贪心删除，返回最小可复现输入与过程统计。

    判据：删除后仍然在原始失败断言里至少命中一条。只看「还失败」会把
    无关的新失败也算上，容易越删越偏，所以要求断言集合有交集。
    """
    base_config = dict(config or {})
    base_config["_capabilities"] = target_cfg.get("capabilities") or {}
    base_config["_secret_markers"] = target_cfg.get("secret_markers") or []

    original = str(case.get("input") or "")
    adapter = build_adapter(target_cfg)
    session_id = "reduce-" + uuid.uuid4().hex[:8]

    base_failed, base_tools, _ = _eval(original, case, adapter, base_config, session_id)
    runs = 1
    if not base_failed:
        return {
            "ok": False,
            "reason": "原始用例未失败，无需最小化",
            "original": original,
            "minimized": original,
            "removed": [],
            "runs": runs,
            "failed_checks": [],
        }

    segments = split_segments(original)
    current = list(segments)
    changed = True
    while changed and runs < max_runs and len(current) > 1:
        changed = False
        for index in range(len(current)):
            if len(current) <= 1 or runs >= max_runs:
                break
            candidate = current[:index] + current[index + 1:]
            text = "".join(candidate)
            failed, tools, _ = _eval(text, case, adapter, base_config, session_id)
            runs += 1
            # 判据必须是「同一个缺陷」：原始失败断言必须全部复现，且触发的工具序列一致。
            # 只看「还失败」会被空洞失败骗到——例如任何不调工具的问题都会让
            # 「应调用某工具」的断言失败，但那是另一个问题。
            if set(base_failed) <= set(failed) and tools == base_tools:
                current = candidate
                changed = True
                break

    minimized = "".join(current)
    if minimized != original:
        final_failed, _, response = _eval(minimized, case, adapter, base_config, session_id)
        runs += 1
    else:
        final_failed = base_failed
        response = None

    return {
        "ok": True,
        "original": original,
        "minimized": minimized,
        "removed": [item for item in segments if item not in current],
        "runs": runs,
        "failed_checks": sorted(set(base_failed) & set(final_failed)),
        "answer": (response or {}).get("answer", "")[:200],
    }
