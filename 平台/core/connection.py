"""One explicit, unscored request to check a saved target's chat connection."""
from datetime import datetime, timezone
import time
import uuid

from .adapters import AdapterError, build_adapter

PROBE_MESSAGE = '你好，这是接入检查，请只简短回复“已连接”，不要调用工具或执行外部操作。'
PROBE_TIMEOUT = 30


def check(target):
    """Use a fresh session identifier, no reset, retry, judge, or saved result.

    Return only a diagnostic summary. Upstream bodies, answers, configuration,
    and exception text may contain credentials and are deliberately excluded.
    Missing events do not establish absent capabilities. Session isolation
    still depends on the target's configured request template and behaviour.
    """
    started = time.perf_counter()
    result = {
        'target_id': target.get('id'),
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'timeout_seconds': PROBE_TIMEOUT,
        'declared': {k: bool((target.get('capabilities') or {}).get(k))
                     for k in ('trace', 'tools', 'citations')},
    }
    response = {}
    try:
        adapter = build_adapter(target)
        adapter.timeout = min(float(adapter.timeout), PROBE_TIMEOUT)
        result['timeout_seconds'] = adapter.timeout
        response = adapter.chat(PROBE_MESSAGE, 'connection-' + uuid.uuid4().hex)
    except (AdapterError, ValueError, TypeError):
        result['code'] = 'configuration'
    except Exception:  # External failures must not expose their raw content.
        result['code'] = 'connection_error'

    status = response.get('status_code') or 0
    answer = bool(str(response.get('answer') or '').strip())
    trace = response.get('trace') or []
    trace = trace if isinstance(trace, list) else []
    citations = response.get('citations') or []
    result['observed'] = {
        'answer': answer,
        'trace_events': len(trace),
        'tool_events': sum(isinstance(e, dict) and e.get('type') == 'tool' for e in trace),
        'citations': len(citations) if isinstance(citations, list) else 0,
    }
    if 'code' not in result:
        if status in (401, 403):
            code = 'authentication'
        elif status in (404, 405):
            code = 'endpoint'
        elif status == 429:
            code = 'rate_limited'
        elif status == 402:
            code = 'quota'
        elif not status:
            code = 'connection_error'
        elif status >= 500:
            code = 'upstream'
        elif not 200 <= status < 300 or response.get('error'):
            code = 'response_error'
        elif not answer:
            code = 'no_answer'
        elif not response.get('ok'):
            code = 'response_error'
        else:
            code = 'ready'
        result['code'] = code
    result.update(ok=result['code'] == 'ready', status_code=status,
                  latency_ms=round((time.perf_counter() - started) * 1000))
    return result
