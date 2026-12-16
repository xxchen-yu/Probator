"""Benchmark reference-set API routes."""

from typing import Any, Dict

from fastapi import APIRouter, Body, HTTPException

from core import benchmark

router = APIRouter()


def _benchmark_call(action, *args):
    try:
        return action(*args)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        if "标签版本已变化" in str(exc):
            raise HTTPException(status_code=409, detail=str(exc))
        raise HTTPException(status_code=400, detail="参考集操作失败：" + str(exc))


@router.get("/api/benchmarks/{set_id}")
def benchmark_overview(set_id: str):
    return _benchmark_call(benchmark.overview, set_id)


@router.get("/api/benchmarks/{set_id}/packet")
def benchmark_packet(set_id: str, reviewer: str = "", split: str = "all"):
    return _benchmark_call(benchmark.packet, set_id, reviewer, split)


@router.post("/api/benchmarks/{set_id}/labels")
def benchmark_labels(set_id: str, payload: Dict[str, Any] = Body(...)):
    return _benchmark_call(benchmark.import_labels, set_id, payload)


@router.get("/api/benchmarks/{set_id}/label-history")
def benchmark_label_history(set_id: str):
    return _benchmark_call(benchmark.review_history, set_id)


@router.post("/api/benchmarks/{set_id}/evaluate")
def benchmark_evaluate(set_id: str, payload: Dict[str, Any] = Body(default={})):
    return _benchmark_call(benchmark.evaluate, set_id, payload.get("split", "development"))


@router.get("/api/benchmarks/{set_id}/reports/{report_id}")
def benchmark_report(set_id: str, report_id: str):
    return _benchmark_call(benchmark.report, set_id, report_id)


@router.get("/api/benchmarks/{set_id}/relations")
def benchmark_relations(set_id: str):
    return _benchmark_call(benchmark.relation_experiment, set_id)


@router.get("/api/benchmarks/{set_id}/scenarios/{scenario_id}")
def benchmark_scenario(set_id: str, scenario_id: str):
    return _benchmark_call(benchmark.scenario, set_id, scenario_id)
