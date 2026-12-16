"""AgentTestHub 命令行入口（CI 门禁用）。

    python run.py                                    # 跑 seed.json 全量，默认门禁
    python run.py --samples 3 --fail-under 95        # 三采样 + 质量分下限
    python run.py --case smoke.json --max-flaky 1    # 允许 1 条不稳定
    python run.py --no-gate                          # 只跑不卡（生成报告用）

退出码：
    0  全部达标
    1  门禁未通过（有失败 / 不稳定 / 分数不达标 / 相对基线回归）
    2  执行异常
"""

from __future__ import annotations

import argparse
import json
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from core import diff as diff_mod
from core import audit as audit_mod
from core import compare as compare_mod
from core import reduce as reduce_mod
from core import stability as stability_mod
from core import runner, store


def _setup_stdout():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def coverage_percent(value):
    minimum = float(value)
    if not 0 <= minimum <= 100:
        raise argparse.ArgumentTypeError("完成率必须在 0 到 100 之间")
    return minimum


def coverage_gate(evaluation, minimum):
    if minimum is None:
        return None
    eligible = evaluation.get("l2_eligible", 0)
    completed = evaluation.get("l2_completed", 0)
    if not eligible:
        return "没有可判回答，无法验证 L2 完成率"
    if completed * 100 < minimum * eligible:
        return "L2 完成 %d/%d，低于要求的 %g%%" % (completed, eligible, minimum)
    return None


def build_parser():
    parser = argparse.ArgumentParser(description="智能体回归测试与上线门禁")
    parser.add_argument("--target", default=None, help="目标 id，默认取配置里的第一个")
    parser.add_argument("--case", default=store.DEFAULT_CASE_FILE, help="用例文件，默认 seed.json")
    parser.add_argument("--samples", type=int, default=None, help="每个用例采样次数")
    parser.add_argument("--concurrency", type=int, default=None, help="并发数")
    judge = parser.add_mutually_exclusive_group()
    judge.add_argument("--judge", dest="judge", action="store_true", help="启用 L2 语义判定")
    judge.add_argument("--no-judge", dest="judge", action="store_false", help="关闭 L2 语义判定")
    parser.set_defaults(judge=None)
    parser.add_argument("--min-l2-coverage", type=coverage_percent,
                        help="要求可判回答中 L2 完成的最低百分比（0-100），无分母时门禁失败")
    parser.add_argument("--fail-under", type=float, default=None, help="加权质量分下限，例如 95")
    parser.add_argument("--max-flaky", type=int, default=0, help="允许的不稳定用例数上限")
    parser.add_argument("--max-fail", type=int, default=0, help="允许的失败用例数上限")
    parser.add_argument("--baseline", default="auto", help="基线 run_id；auto=同目标上一轮；none=不对比")
    parser.add_argument("--no-gate", action="store_true", help="不因门禁失败而返回非零退出码")
    parser.add_argument("--json-out", default=None, help="把本次运行记录另存为指定路径")
    parser.add_argument("--minimize", default=None,
                        help="只做失败用例最小化：传入用例 id，输出仍能复现的最短输入")
    parser.add_argument("--audit", action="store_true",
                        help="只做用例集体检：覆盖矩阵、质量问题与缺口清单，不调用被测对象")
    parser.add_argument("--compare", default=None,
                        help="横向对比：传入多个 run_id（逗号分隔），输出排行与维度矩阵")
    parser.add_argument("--stability", default=None,
                        help="判定稳定性：传入历史 run_id，对已落盘响应重复判定，统计断言翻转率")
    parser.add_argument("--repeats", type=int, default=3, help="稳定性检测的重复判定次数，默认 3")
    parser.add_argument("--limit", type=int, default=20, help="稳定性检测最多取多少条用例，默认 20")
    return parser


def pick_target(config, target_id):
    targets = config.get("targets") or []
    if not targets:
        raise SystemExit("配置里没有被测目标，请先编辑 config.json")
    target = store.select_target(config, target_id, allow_default=True)
    if target is not None:
        return target
    raise SystemExit("找不到目标 id：%s（可选：%s）" % (target_id, "、".join(t.get("id", "") for t in targets)))


def main():
    _setup_stdout()
    args = build_parser().parse_args()

    config = store.load_config()
    store.apply_llm_config(config)

    # 多运行横向对比：不需要选目标，直接读历史记录
    if args.compare:
        ids = [item.strip() for item in args.compare.split(",") if item.strip()]
        runs = [store.load_run(run_id) for run_id in ids]
        missing = [run_id for run_id, run in zip(ids, runs) if not run]
        if missing:
            print("找不到运行记录：%s" % "、".join(missing))
            return 2
        result = compare_mod.compare_runs(runs)
        if not result.get("ok"):
            print(result.get("reason") or "对比失败")
            return 2
        if result.get("warning"):
            print("⚠ %s" % result["warning"])
        print("横向对比：%d 份运行，交集用例 %d 条" % (len(result["runs"]), result["case_count"]))
        print("")
        print("%-4s %-26s %-16s %7s %8s %8s" % ("排名", "运行", "目标", "分数", "通过率", "用例"))
        for item in result["ranking"]:
            row = next(row for row in result["runs"] if row["run_id"] == item["run_id"])
            print("%-4d %-26s %-16s %7s %7s%% %4s/%-4s" % (
                item["rank"], (item["run_id"] or "")[:26], (row["target"] or "")[:14],
                row["score"], row["pass_rate"], row["passed"], row["total"]))
        print("")
        print("维度通过率：")
        header = "  %-12s %6s " % ("维度", "权重") + " ".join(
            "%8s" % (row["run_id"] or "")[-8:] for row in result["runs"])
        print(header)
        for dim in result["dimensions"]:
            cells = " ".join(
                "%8s" % ((str(dim["rows"].get(row["run_id"])) + "%") if dim["rows"].get(row["run_id"]) is not None else "–")
                for row in result["runs"])
            print("  %-12s %5d%% %s" % (dim["label"], round((dim["weight"] or 0) * 100), cells))
        print("")
        for row in result["runs"]:
            passed = result["unique_pass"].get(row["run_id"]) or []
            failed = result["unique_fail"].get(row["run_id"]) or []
            if passed or failed:
                print("  %s 独占通过 %d 条%s；独占失败 %d 条%s" % (
                    row["run_id"], len(passed), ("（%s）" % "、".join(passed[:5])) if passed else "",
                    len(failed), ("（%s）" % "、".join(failed[:5])) if failed else ""))
        return 0

    target = pick_target(config, args.target)
    cases = store.load_cases(args.case)
    if not cases:
        print("用例集为空：%s" % args.case)
        return 2

    if args.audit:
        result = audit_mod.audit_cases(cases)
        print("用例体检：%s（%d 条）　覆盖评分 %.1f%%" % (
            args.case, result["cases"], result["coverage_score"]))
        print("")
        print("维度覆盖：")
        for row in result["dimensions"]:
            print("  %-10s %3d 条  %s" % (row["label"], row["count"], "" if row["enabled"] else "⚠ 偏少"))
        print("")
        print("特有风险覆盖：")
        for row in result["risks"]:
            print("  %-8s %3d 条  %s" % (row["name"], row["count"], "" if row["enabled"] else "⚠ 偏少"))
        print("")
        print("工具断言覆盖：")
        for row in result["tools"]:
            print("  %-24s %3d 次  %s" % (row["name"], row["count"], "" if row["enabled"] else "⚠ 偏少"))
        if result["gaps"]:
            print("")
            print("缺口与问题（%d 项）：" % len(result["gaps"]))
            for item in result["gaps"]:
                print("  %s %s" % ("✗" if item["level"] == "bad" else "⚠", item["text"]))
        return 0

    runner_cfg = dict(config.get("runner") or {})
    if args.samples:
        runner_cfg["samples"] = args.samples
    if args.concurrency:
        runner_cfg["concurrency"] = args.concurrency
    config["runner"] = runner_cfg

    use_judge = bool((config.get("judge") or {}).get("enabled")) if args.judge is None else args.judge

    # 只做判定稳定性，不重跑被测对象
    if args.stability:
        run = store.load_run(args.stability)
        if not run:
            print("找不到运行记录：%s" % args.stability)
            return 2
        snapshot = run.get("case_snapshot")
        by_id = {item.get("id"): item for item in (snapshot if snapshot is not None else
                  store.load_cases(run.get("case_file") or args.case))}
        config = dict(config, _capabilities=(run.get("provenance") or {}).get("capabilities") or {})
        results = []
        for record in run.get("results") or []:
            if args.limit and len(results) >= args.limit:
                break
            case = by_id.get(record.get("id"))
            response = record.get("response")
            if not case or not response:
                continue
            item = stability_mod.stability_of_case(case, response, config, repeats=args.repeats)
            item["case_id"] = record.get("id")
            results.append(item)
        summary = stability_mod.summarize(results)
        print("语义判定完成 %d，跳过 %d；完整验证 %d 条" % (
            summary["l2_completed"], summary["l2_skipped"], summary["l2_validated_cases"]))
        print("判定稳定性：%s　%d 条用例 × %d 次判定" % (args.stability, summary["cases"], args.repeats))
        print("断言翻转率 %.1f%%（%d/%d）　不稳定用例 %d 条　最大分差 %.2f" % (
            summary["flip_rate"], summary["flaky_checks"], summary["checks"],
            summary["unstable_cases"], summary["max_score_spread"]))
        for item in summary["worst"]:
            print("  ! %-8s 翻转 %5.1f%%  分数 %s  断言 %s" % (
                item["case_id"], item["flip_rate"],
                item["score_spread"], "、".join(item["flaky"])))
        if summary["by_check"]:
            print("翻转最多的断言：%s" % "、".join(
                "%s×%d" % (item["check"], item["cases"]) for item in summary["by_check"]))
        return 0

    # 只做最小化，不跑整轮
    if args.minimize:
        case = next((item for item in cases if item.get("id") == args.minimize), None)
        if case is None:
            print("找不到用例 id：%s" % args.minimize)
            return 2
        print("最小化：%s　%s" % (case.get("id"), case.get("title") or ""))
        print("目标：%s（%s）" % (target.get("name"), target.get("base_url")))
        result = reduce_mod.minimize(case, target, config)
        if not result.get("ok"):
            print(result.get("reason") or "最小化失败")
            return 0
        print("")
        print("原始输入（%d 字）：%s" % (len(result["original"]), result["original"]))
        print("最小输入（%d 字）：%s" % (len(result["minimized"]), result["minimized"]))
        if result.get("removed"):
            print("删除片段：%s" % " | ".join(result["removed"]))
        print("失败断言：%s" % "、".join(result["failed_checks"]))
        print("执行次数：%d" % result["runs"])
        return 0

    print("目标：%s（%s）" % (target.get("name"), target.get("base_url")))
    print("用例：%s × %d 条　采样 %d 次　并发 %d　判定 %s" % (
        args.case, len(cases), runner_cfg.get("samples", 1),
        runner_cfg.get("concurrency", 4), "L1+L2+L3" if use_judge else "L1+L3"))
    print("执行中…")

    run = runner.run_suite(target, cases, config, use_judge=use_judge, case_file=args.case)
    summary = run["summary"]
    evaluation = summary.get("evaluation") or {}
    print("L2 完成 %d/%d 个可判回答，跳过 %d，未运行 %d，规则分歧 %d" % tuple(
        evaluation.get(key, 0) for key in ("l2_completed", "l2_eligible", "l2_skipped", "l2_not_run", "l2_disagreements")))

    print("")
    print("运行编号：%s" % run["run_id"])
    score_text = "未形成完整分数" if summary["score"] is None else "%.2f" % summary["score"]
    print("加权质量分 %s　通过率 %.2f%%　用例 %d/%d　不稳定 %d　断言 %d/%d" % (
        score_text, summary["pass_rate"], summary["passed"], summary["total"],
        summary.get("flaky", 0), summary["checks_passed"], summary["checks_total"]))
    if summary.get("incomplete"):
        sampling = summary["sampling"]
        print("  执行未完成 %d 条；采样完成 %d/%d，不能据此判定业务通过或稳定度" % (
            summary["incomplete"], sampling["completed"], sampling["planned"]))
    if summary.get("stopped_early"):
        print("  ⚠ 已按 stop_on_fail 提前终止：本批只执行 %d/%d 条用例" % (
            summary.get("executed", summary["total"]), len(cases)))
    for bucket in summary.get("by_dimension") or []:
        if not bucket["total"]:
            continue
        print("  %-10s %2d/%-2d  %5.1f%%  (权重 %d%%)" % (
            bucket["label"], bucket["passed"], bucket["total"], bucket["pass_rate"],
            round(bucket["weight"] * 100)))

    if summary.get("flaky_cases"):
        print("")
        print("不稳定用例：")
        for item in summary["flaky_cases"]:
            print("  ! %s  %d/%d  飘移断言：%s" % (
                item["case_id"], item["pass_count"], item["samples"],
                "、".join(item.get("flaky_checks") or []) or "-"))

    if summary.get("defects"):
        print("")
        print("失败用例：")
        for item in summary["defects"][:12]:
            first = (item.get("failed_checks") or [{}])[0]
            print("  x %s [%s] %s ← %s" % (item["case_id"], item["severity"],
                                           item.get("root_cause") or "-", first.get("label") or "-"))

    # ---- 回归对比 ----
    base_run = None
    if args.baseline != "none":
        if args.baseline == "auto":
            base_run = store.find_previous_run(target.get("id"), args.case, exclude_run_id=run["run_id"], before_run_id=run["run_id"])
        else:
            base_run = store.load_run(args.baseline)
    diff_result = None
    if base_run:
        diff_result = diff_mod.compare(base_run, run)
        print("")
        delta_score = diff_result["delta"]["score"]
        print("对比基线 %s：得分变化 %s　通过率 %+g 个百分点" % (
            base_run["run_id"], "未形成完整分数" if delta_score is None else "%+g" % delta_score,
            diff_result["delta"]["pass_rate"]))
        counts = diff_result["counts"]
        print("  回归 %d　新增不稳定 %d　修复 %d　转稳 %d" % (
            counts["regressed"], counts["new_flaky"], counts["improved"], counts["stabilized"]))
        for item in diff_result["transitions"]["regressed"]:
            print("  ↓ %s  %s → %s  %s" % (
                item["case_id"], item["base_status"], item["head_status"],
                "、".join(item.get("new_failed_checks") or []) or ""))
        for item in diff_result["transitions"]["new_flaky"]:
            print("  ~ %s  %s → %s" % (item["case_id"], item["base_status"], item["head_status"]))
        if diff_result.get("warning"):
            print("  ⚠ %s" % diff_result["warning"])
    else:
        print("")
        print("对比基线：无可对比的历史运行（首次运行请以此结果为基线）")

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as file:
            json.dump(run, file, ensure_ascii=False, indent=2)
        print("运行记录已另存：%s" % args.json_out)

    # ---- 门禁 ----
    reasons = []
    coverage_failure = coverage_gate(evaluation, args.min_l2_coverage)
    if coverage_failure:
        reasons.append(coverage_failure)
    if summary.get("incomplete"):
        reasons.append("执行未完成 %d 条，需重跑" % summary["incomplete"])
    failed = summary["total"] - summary["passed"] - summary.get("incomplete", 0)
    if failed > args.max_fail:
        reasons.append("失败用例 %d 条超过上限 %d" % (failed, args.max_fail))
    if summary.get("flaky", 0) > args.max_flaky:
        reasons.append("不稳定用例 %d 条超过上限 %d" % (summary.get("flaky", 0), args.max_flaky))
    if args.fail_under is not None and summary["score"] is not None and summary["score"] < args.fail_under:
        reasons.append("质量分 %.2f 低于下限 %g" % (summary["score"], args.fail_under))
    if diff_result and diff_result["blocking"]:
        reasons.append("相对基线出现回归（%d 条回归 + %d 条新增不稳定）" % (
            diff_result["counts"]["regressed"], diff_result["counts"]["new_flaky"]))

    print("")
    if reasons:
        print("门禁未通过：")
        for reason in reasons:
            print("  - %s" % reason)
        print("退出码 1" + ("（--no-gate 已忽略）" if args.no_gate else ""))
        return 0 if args.no_gate else 1
    print("门禁通过")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print("执行异常：%s: %s" % (type(exc).__name__, exc))
        raise SystemExit(2)


