"""Check local acceptance readiness. No key printing, labels, model evaluation or target writes."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import benchmark, store
from core.adapters import build_adapter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = {"checked_at": datetime.now(timezone.utc).isoformat(), "platform": {}, "targets": []}
    for path in ("/validation", "/static/validation.js", "/api/benchmarks/agent-reference-v1/label-history",
                 "/api/benchmarks/agent-reference-v1/scenarios/realestate", "/api/benchmarks/agent-reference-v1/scenarios/research"):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8500" + path, timeout=5) as response:
                result["platform"][path] = response.status
        except (urllib.error.URLError, OSError) as exc:
            result["platform"][path] = type(exc).__name__
    for target in store.load_config()["targets"]:
        if target["id"] not in ("external-real-estate", "astk-research"):
            continue
        try:
            adapter = build_adapter(target)
            adapter.timeout = min(float(adapter.timeout), 5)
            health = adapter.health()
            result["targets"].append({"id": target["id"], "reachable": health.get("reachable")})
        except Exception as exc:
            result["targets"].append({"id": target["id"], "reachable": False, "error_type": type(exc).__name__})
    overview = benchmark.overview("agent-reference-v1")
    result.update(reference_counts=overview["freeze"]["counts"], label_counts=overview["review_counts"],
                  dataset_sha256=overview["freeze"]["dataset_sha256"],
                  scope="健康接口不验证对话鉴权、模型可用性或实际业务能力。未向目标发送业务输入，未写入人工标签。")
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as out:
            out.write(rendered)
    print(rendered)


if __name__ == "__main__":
    main()
