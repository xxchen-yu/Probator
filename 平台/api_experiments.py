"""Routes for the experiment workspace. External calls are opt-in POSTs only."""
from pathlib import Path

from fastapi import APIRouter, HTTPException
from core import benchmark, experiments, model_api, run_analysis, state_lab, store

router = APIRouter(prefix='/api/experiments')


def _call(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (KeyError, TypeError, OSError) as exc:
        raise HTTPException(422, '档案字段缺失或存储异常，请检查原始运行') from exc


def _config(payload):
    enabled = payload.get('model', False)
    if type(enabled) is not bool: raise HTTPException(422, '模型开关必须为布尔值')
    if enabled:
        cfg = store.apply_llm_config(store.load_config())
        cfg['judge']['timeout'] = 15
        return cfg


@router.get('/catalog')
def catalog(index_only: bool = False):
    captures = sorted(p.parent.name for p in benchmark.DATA.glob('capture-*/freeze.json'))
    if index_only:
        # The exhibit can reference older runs. Check filenames without loading private reports.
        ids = sorted(p.stem for p in Path(store.RUNS_DIR).glob('*.json') if p.is_file())
        return {'run_ids': ids, 'captures': captures}
    return {'faults': state_lab.FAULTS, 'runs': store.list_runs(30), 'captures': captures}


@router.post('/mutations')
def mutations():
    return _call(experiments.mutations)


@router.post('/schedule')
def schedule(payload: dict):
    with model_api.measure() as usage:
        result = _call(experiments.schedule, payload.get('budget', 5), payload.get('faults'), _config(payload))
    return {**result, 'usage': usage}


@router.get('/runs/{run_id}')
def analysis(run_id: str):
    return _call(run_analysis.analyze, run_id)


@router.post('/sample')
def inspect_sample(payload: dict):
    return _call(run_analysis.inspect, payload.get('run_id'), payload.get('case_id'), payload.get('index'),
                 _config(payload), payload.get('sha256'))


@router.post('/regressions')
def regression(payload: dict):
    if payload.get('confirm') is not True: raise HTTPException(422, '请先确认保存原始用例')
    return _call(run_analysis.save_regression, payload.get('run_id'), payload.get('case_id'), payload.get('index'), payload.get('sha256'))


@router.post('/capture')
def capture(payload: dict):
    if payload.get('confirm') is not True: raise HTTPException(422, '请先确认冻结本机运行')
    return _call(benchmark.capture, payload.get('run_id'), payload.get('sha256'))
