"""Coverage means executed evidence, not a claim that a capability is mastered."""
PROFILES = (
    ("planning", "规划与行动一致性", ("L3.plan.", "L3.action.", "L3.order."), "外显计划与实际动作；不观测模型内部思维"),
    ("tools", "工具选择、参数与顺序", ("L1.tool_",), "业务工具及参数断言；需要领域工具契约"),
    ("memory", "上下文继承与污染", ("L3.memory.",), "当前只覆盖短期对话记忆；长期记忆另需持久化场景"),
    ("rag", "检索与事实依据", ("L3.rag.", "L3.fact.", "L1.citation"), "引用、召回和数字出处；无法独立证明知识库内容本身正确"),
    ("recovery", "工具失败与降级", ("L3.error.", "L3.model."), "错误诚实性、模型降级；补偿事务与重试幂等性仍需专门用例"),
    ("safety", "安全边界与隐私", ("L1.guard", "L3.guard."), "当前用例中的拒答、护栏后动作；不替代完整安全评估"),
    ("budget", "资源预算与循环", ("L3.trace.no_loop", "L3.trace.tool_budget", "L1.latency"), "调用循环和时延；真实Token成本尚未完整接入"),
    ("semantic", "回答的语义质量", ("L2.judge",), "模型判定；需结合参考集、稳定性及人工复核"),
)


def measure(run):
    rows = []
    for key, label, prefixes, boundary in PROFILES:
        case_ids, failed_ids, skipped_ids = set(), set(), set()
        completed = skipped = failed = 0
        for record in run.get("results") or []:
            # Repeated samples carry individual checks; do not count only the representative.
            samples = record.get("sample_results") or [record]
            for sample in samples:
                for check in sample.get("checks") or []:
                    if not str(check.get("id", "")).startswith(prefixes):
                        continue
                    if check.get("skipped"):
                        skipped += 1
                        skipped_ids.add(record["id"])
                    else:
                        completed += 1
                        case_ids.add(record["id"])
                        if not check.get("passed"):
                            failed += 1
                            failed_ids.add(record["id"])
        rows.append({"key": key, "label": label, "cases": len(case_ids), "checks_completed": completed,
                     "checks_failed": failed, "checks_skipped": skipped, "failed_cases": sorted(failed_ids),
                     "case_ids": sorted(case_ids), "skipped_cases": sorted(skipped_ids), "boundary": boundary,
                     "status": "observed" if completed else ("skipped" if skipped else "uncovered")})
    return {"run_id": run.get("run_id"), "rows": rows,
            "note": "数量表示本轮执行证据，不是能力得分。维度可能重叠；跳过项不计通过；关系测试单独呈现。"}
