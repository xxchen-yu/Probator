"""Isolated browser fixture using the real app/runner; never calls an Agent/model.

Run from 平台: python tests/preview_progress.py [--data-dir <previous fixture path>]
Only generated fixture runs/checkpoints live in this dedicated temporary directory.
"""
import argparse
import copy
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uvicorn
from fastapi.responses import JSONResponse
from core import runner, store
import server


class OfflineAdapter:
    timeout = 10

    def health(self):
        return {"reachable": True, "status_code": 200, "latency_ms": 0,
                "raw": {"engine": "offline-browser-fixture"}}

    def reset(self, _session_id):
        return {"reset": True}

    def chat(self, message, _session_id):
        time.sleep(10)
        return {"ok": True, "status_code": 200, "answer": "离线固定响应：" + message,
                "trace": [], "citations": [], "latency_ms": 10000}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir')
    args = parser.parse_args()
    runtime = ROOT / '.runtime'
    runtime.mkdir(exist_ok=True)
    if args.data_dir:
        directory = Path(args.data_dir).resolve()
        if directory.parent != runtime or not (directory / 'browser-fixture').is_file():
            parser.error('Use the dedicated fixture directory printed on first launch.')
    else:
        directory = Path(tempfile.mkdtemp(prefix='progress-ui-', dir=str(runtime)))
        (directory / 'browser-fixture').touch()
    store.RUNS_DIR = str(directory / 'runs')
    store.RUN_PROGRESS_DIR = str(directory / 'runs' / '.jobs')
    store.CASES_DIR = str(directory / 'cases')
    target = {'id': 'offline-browser-fixture', 'name': '离线回归夹具（不代表真实 Agent）',
              'type': 'http_json', 'base_url': 'http://127.0.0.1:8511',
              'capabilities': {'trace': False, 'tools': False, 'citations': False}}
    config = {'targets': [target], 'judge': {'enabled': False},
              'runner': {'concurrency': 1, 'samples': 1, 'retry': 0}}
    cases = [{'id': 'UI-%02d' % i, 'title': '离线浏览器回归 %d' % i,
              'dimension': 'functional', 'priority': 'P1', 'input': '固定输入 %d' % i,
              'assert': {'answer_contains': ['固定输入 %d' % i]}} for i in range(1, 7)]
    store.save_cases(cases, 'browser_fixture.json')
    store.load_config = lambda: copy.deepcopy(config)
    store.apply_llm_config = lambda value: value
    runner.build_adapter = lambda _target: OfflineAdapter()
    server.build_adapter = lambda _target: OfflineAdapter()
    progress_reads = {}

    @server.app.middleware('http')
    async def transient_disconnect(request, call_next):
        if request.url.path.startswith('/api/run/') and request.url.path.endswith('/progress'):
            job = request.url.path.split('/')[3]
            progress_reads[job] = progress_reads.get(job, 0) + 1
            if progress_reads[job] in (3, 4):
                return JSONResponse({'detail': 'offline fixture: temporary disconnect'}, status_code=503)
        return await call_next(request)

    print('FIXTURE_DATA=' + str(directory), flush=True)
    uvicorn.run(server.app, host='127.0.0.1', port=8511, log_level='warning')


if __name__ == '__main__':
    main()
