"""Read-only, allowlisted experiment evidence. Never returns model configuration."""
import json
from pathlib import Path

from . import coverage, relations, store

DIRECTORY = Path(store.BASE_DIR) / "experiments" / "20261209"
ARTIFACTS = {
    "layers": "layers.json", "calibration": "calibration.json", "stability": "stability.json",
    "reference": "judge-reference-result.json", "reference-input": "judge-reference.json",
    "generation": "generation.json", "methods": "METHODS.md", "acceptance": "ACCEPTANCE.md",
    "reviews": "reviews.json", "platform-replay": "platform-replay.json",
}


def artifact_path(name):
    return DIRECTORY / ARTIFACTS[name] if name in ARTIFACTS else None


def _read(name, fallback=None):
    path = DIRECTORY / name
    if not path.is_file():
        return fallback
    return json.loads(path.read_text(encoding="utf-8"))


def collect():
    manifest = _read("manifest.json", {})
    run_id = manifest.get("campus_run", "20261209-005150-9280")
    run = store.load_run(run_id) or {}
    external = store.load_run(manifest.get("external_run", "20261209-005606-d5bd")) or {}
    reference = _read("judge-reference-result.json")
    stability = _read("stability.json")
    generation = _read("generation.json", {})
    return {
        "date": "2026-12-09", "scope": "评估测试工具能否发现并解释缺陷，不以被测Agent通过率提升为目标",
        "campus": {"run_id": run_id, "summary": run.get("summary"), "coverage": coverage.measure(run)},
        "external": {"run_id": external.get("run_id"), "summary": external.get("summary"),
                     "failures": [{"id": r["id"], "title": r.get("title"), "input": r.get("input"),
                                   "answer": (r.get("response") or {}).get("answer"),
                                   "checks": [c for c in r.get("checks") or [] if not c.get("passed") and not c.get("skipped")]}
                                  for r in external.get("results") or [] if not r.get("passed")]},
        "layers": _read("layers.json"), "reference": reference, "stability": stability,
        "reviews": _read("reviews.json", []), "platform_replay": _read("platform-replay.json"),
        "generation": {"accepted": len(generation.get("accepted") or []), "rejected": len(generation.get("rejected") or []),
                       "review": generation.get("review"), "execution_run": manifest.get("generated_run", "20261209-005311-5490")},
        "relations": relations.list_jobs(),
        "artifacts": [{"name": name, "file": filename} for name, filename in ARTIFACTS.items() if (DIRECTORY / filename).is_file()],
        "limitations": ["缺少独立人工金标和真实用户验收，合成参考集不能证明普遍准确率", "被测模型和判定模型同供应商，可能存在共同偏差", "当前外部房产项目仅验证空知识库和会话场景，尚未覆盖真实房源业务", "长期记忆、多智能体协作、事务幂等、完整鉴权矩阵仍需专门测试环境", "早期曾同时修改校园演示Agent和平台，历史通过率变化不能证明测试工具更有效；本阶段冻结被测Agent"]
    }
