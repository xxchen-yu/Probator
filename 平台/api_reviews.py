"""Human review and replay API routes."""

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException

from core import reviews

router = APIRouter()


def _review_call(action, *args):
    try:
        return action(*args)
    except reviews.ReviewError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))
    except (ValueError, TypeError, OSError) as exc:
        raise HTTPException(status_code=400, detail="复核操作失败：" + str(exc))


@router.get("/api/runs/{run_id}/cases/{case_id}/reviews")
def case_reviews(run_id: str, case_id: str, sample_index: Optional[int] = None):
    return _review_call(reviews.context, run_id, case_id, sample_index)


@router.post("/api/runs/{run_id}/cases/{case_id}/reviews")
def save_case_review(run_id: str, case_id: str, payload: Dict[str, Any] = Body(...)):
    return _review_call(reviews.add_review, run_id, case_id, payload)


@router.post("/api/runs/{run_id}/cases/{case_id}/reviews/revisions")
def save_case_revision(run_id: str, case_id: str, payload: Dict[str, Any] = Body(...)):
    return _review_call(reviews.revise, run_id, case_id, payload)


@router.post("/api/runs/{run_id}/cases/{case_id}/reviews/replays")
def replay_case_review(run_id: str, case_id: str, payload: Dict[str, Any] = Body(...)):
    return _review_call(reviews.replay, run_id, case_id, payload)


@router.get("/api/runs/{run_id}/cases/{case_id}/reviews/export")
def export_case_review(run_id: str, case_id: str, sample_index: Optional[int] = None):
    return _review_call(reviews.export, run_id, case_id, sample_index)
