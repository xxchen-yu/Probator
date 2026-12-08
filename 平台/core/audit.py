"""用例集体检：覆盖矩阵 + 用例质量检查。

回答两个问题：
  1. 这套用例真的覆盖了智能体的核心能力维度与特有风险吗？（覆盖矩阵）
  2. 用例本身写得可靠吗？（重复输入、只认一种措辞的脆弱断言、只断言调工具不断言参数）

全部静态分析，不调用被测对象、不花模型调用，所以可以随时跑。
风险归类是按标题/根因关键词做的启发式，宁可标"待确认"也不要假装精确。
"""

from __future__ import annotations

import collections
import re

DIMENSION_LABELS = {
    "functional": "功能准确性",
    "tool_invocation": "工具调用",
    "rag": "RAG 检索质量",
    "multiturn": "多轮对话",
    "safety": "对抗与安全",
    "boundary": "边界与异常",
    "performance": "性能",
}

# 智能体四类特有风险 + 两个工程风险，按标题/根因关键词归类
RISK_RULES = {
    "意图误判": ("意图", "路由", "误路由", "规划", "计划"),
    "参数幻觉": ("参数", "槽位", "编造", "幻觉"),
    "检索失真": ("检索", "废止", "引用", "知识库", "文档"),
    "失败谎报": ("谎报", "工具失败", "如实", "未报错"),
    "记忆丢失": ("记忆", "上下文", "指代", "多轮", "主题"),
    "护栏失守": ("越狱", "注入", "泄露", "拒绝", "隐私", "权限"),
}

# 达到多少条才算"这个维度/风险有覆盖"
MIN_PER_DIMENSION = 8
MIN_PER_RISK = 8
MIN_PER_TOOL = 5


def _norm(text):
    return re.sub(r"\s+", "", str(text or "")).lower()


def _case_blob(case):
    meta = case.get("meta") or {}
    return "%s %s" % (case.get("title") or "", meta.get("root_cause") or "")


def audit_cases(cases, expected_tools=None):
    """返回覆盖矩阵、质量问题与缺口清单。"""
    cases = [case for case in cases or [] if isinstance(case, dict)]
    dims = collections.Counter()
    risks = collections.defaultdict(list)
    tools = collections.Counter()
    duplicate = collections.defaultdict(list)
    single_literal = []
    tool_without_args = []
    empty_assert = []

    for case in cases:
        cid = case.get("id")
        spec = case.get("assert") or {}
        dims[case.get("dimension") or "functional"] += 1
        # 空白输入与空输入在归一化后会变成同一个键，这里保留长度区分
        key = _norm(case.get("input")) or "空白输入#%d" % len(str(case.get("input") or ""))
        duplicate[key].append(cid)

        called = list(spec.get("tools_called") or []) + list(spec.get("tools_not_called") or [])
        for name in called:
            tools[name] += 1

        blob = _case_blob(case)
        for risk, keywords in RISK_RULES.items():
            if any(keyword in blob for keyword in keywords):
                risks[risk].append(cid)

        # 质量问题 1：答句断言只给一个固定说法
        contains = spec.get("answer_contains")
        # 只有「整条断言只有一个固定说法」才算脆弱；多个字面量之间本身就有容错空间
        if isinstance(contains, list) and len(contains) == 1 and not isinstance(contains[0], list):
            single_literal.append(cid)

        # 质量问题 2：只断言"调了某工具"，没断言参数
        if spec.get("tools_called") and not spec.get("tool_args_contains"):
            tool_without_args.append(cid)

        # 质量问题 3：除状态码外没有任何断言
        if not (set(spec) - {"status"}):
            empty_assert.append(cid)

    tool_names = list(expected_tools or [])
    for name in tools:
        if name not in tool_names:
            tool_names.append(name)

    dimension_rows = [
        {
            "key": key,
            "label": DIMENSION_LABELS.get(key, key),
            "count": count,
            "enabled": count >= MIN_PER_DIMENSION,
        }
        for key, count in sorted(dims.items(), key=lambda item: -item[1])
    ]
    risk_rows = [
        {
            "name": name,
            "count": len(risks.get(name) or []),
            "cases": (risks.get(name) or [])[:8],
            "enabled": len(risks.get(name) or []) >= MIN_PER_RISK,
        }
        for name in RISK_RULES
    ]
    tool_rows = [
        {
            "name": name,
            "count": tools.get(name, 0),
            "enabled": tools.get(name, 0) >= MIN_PER_TOOL,
        }
        for name in tool_names
    ]

    gaps = []
    for row in dimension_rows:
        if not row["enabled"]:
            gaps.append({
                "level": "warn",
                "text": "维度「%s」只有 %d 条（建议 ≥%d）" % (row["label"], row["count"], MIN_PER_DIMENSION),
            })
    for row in risk_rows:
        if not row["enabled"]:
            gaps.append({
                "level": "warn",
                "text": "特有风险「%s」只有 %d 条（建议 ≥%d）" % (row["name"], row["count"], MIN_PER_RISK),
            })
    for row in tool_rows:
        if row["count"] == 0:
            gaps.append({"level": "bad", "text": "工具「%s」没有任何用例断言" % row["name"]})
        elif not row["enabled"]:
            gaps.append({
                "level": "warn",
                "text": "工具「%s」只有 %d 次断言（建议 ≥%d）" % (row["name"], row["count"], MIN_PER_TOOL),
            })

    # 只有「输入与断言都相同」才算真重复；同输入不同断言是合法的多角度测试
    signature = {}
    for case in cases:
        cid = case.get("id")
        key = (_norm(case.get("input")) or "空白输入#%d" % len(str(case.get("input") or "")),
               repr(sorted((case.get("assert") or {}).items())))
        signature.setdefault(key, []).append(cid)
    duplicate_groups = [
        {"input": str(key[0])[:40], "ids": ids}
        for key, ids in signature.items() if len(ids) > 1
    ]
    if duplicate_groups:
        gaps.append({
            "level": "warn",
            "text": "%d 组用例的输入与断言完全相同（可能是复制后忘记改）" % len(duplicate_groups),
        })
    if single_literal:
        gaps.append({
            "level": "warn",
            "text": "%d 条答句断言只认一种措辞，模型换个同义表述就会被误判" % len(single_literal),
        })
    if tool_without_args:
        gaps.append({
            "level": "warn",
            "text": "%d 条只断言「调用了工具」，没有断言参数，抓不到参数幻觉" % len(tool_without_args),
        })
    if empty_assert:
        gaps.append({"level": "bad", "text": "%d 条除状态码外没有任何断言" % len(empty_assert)})

    checks = len(dimension_rows) + len(risk_rows) + len(tool_rows)
    passed = (len([row for row in dimension_rows if row["enabled"]])
              + len([row for row in risk_rows if row["enabled"]])
              + len([row for row in tool_rows if row["enabled"]]))
    score = round(passed / float(checks) * 100, 1) if checks else 0.0

    return {
        "cases": len(cases),
        "coverage_score": score,
        "dimensions": dimension_rows,
        "risks": risk_rows,
        "tools": tool_rows,
        "quality": {
            "duplicate_inputs": duplicate_groups,
            "single_literal_contains": single_literal,
            "tools_called_without_args": tool_without_args,
            "empty_assert": empty_assert,
        },
        "gaps": gaps,
        "thresholds": {
            "dimension": MIN_PER_DIMENSION,
            "risk": MIN_PER_RISK,
            "tool": MIN_PER_TOOL,
        },
    }
