"""Shared model transport: Chat Completions and Responses, including tool calls."""
import http.client
import json
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar

from .safe_http import open_url


_meter = ContextVar('model_meter', default=None)


def normalize_usage(raw):
    if not isinstance(raw, dict):
        return None
    result = {'input_tokens': raw.get('input_tokens', raw.get('prompt_tokens')),
              'output_tokens': raw.get('output_tokens', raw.get('completion_tokens')),
              'calls': raw.get('calls', 1), 'unknown': raw.get('unknown', 0), 'errors': raw.get('errors', 0)}
    if any(type(v) is not int or not 0 <= v <= 10**12 for v in result.values()):
        return None
    if max(result['errors'], result['unknown']) > result['calls'] or (
            not result['calls'] and (result['input_tokens'] or result['output_tokens'])):
        return None
    return result


@contextmanager
def measure():
    stats = dict(calls=0, errors=0, input_tokens=0, output_tokens=0, unknown=0)
    token = _meter.set(stats)
    try:
        yield stats
    finally:
        _meter.reset(token)


def responses_body(body):
    request = {"model": body["model"], "input": body.get("messages") or [],
               "store": False, "stream": False}
    if body.get("tools"):
        request["tools"] = [dict(type="function", **tool["function"]) for tool in body["tools"]]
        request["tool_choice"] = body.get("tool_choice", "auto")
        request["parallel_tool_calls"] = False
    if body.get("response_format"):
        request["text"] = {"format": body["response_format"]}
    # Reasoning models may reject temperature. Keep their default sampling.
    if str(body["model"]).startswith(("gpt-5", "gpt-6", "o1", "o3", "o4")):
        request["reasoning"] = {"effort": "low"}
    elif "temperature" in body:
        request["temperature"] = body["temperature"]
    return request


def completion_response(payload):
    if payload.get("error") or payload.get("status") in ("failed", "incomplete", "cancelled"):
        raise ValueError("Model response failed or incomplete: %s" % payload.get("status"))
    texts, calls = [], []
    for item in payload.get("output") or []:
        if item.get("type") == "message":
            texts.extend(part.get("text") or "" for part in item.get("content") or []
                         if part.get("type") == "output_text")
        elif item.get("type") == "function_call":
            calls.append({"id": item.get("call_id"), "type": "function",
                          "function": {"name": item.get("name"),
                                       "arguments": item.get("arguments") or "{}"}})
    return {"choices": [{"message": {"content": "".join(texts), "tool_calls": calls}}],
            "usage": payload.get("usage"), "id": payload.get("id")}


def request_model(url, body, api_key, timeout=60):
    stats = _meter.get()
    if stats is None:
        return _send(url, body, api_key, timeout)
    stats['calls'] += 1
    try:
        result = _send(url, body, api_key, timeout)
    except Exception:
        stats['errors'] += 1
        stats['unknown'] += 1
        raise
    usage = normalize_usage(result.get('usage')) if isinstance(result, dict) else None
    if not usage or usage['unknown']:
        stats['unknown'] += 1
    else:
        for key in ('input_tokens', 'output_tokens'):
            stats[key] += usage[key]
    return result


def _send(url, body, api_key, timeout):
    is_responses = str(url).rstrip("/").endswith("/responses")
    wire = responses_body(body) if is_responses else body
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    request = urllib.request.Request(url, data=json.dumps(wire, ensure_ascii=False).encode("utf-8"),
                                     headers=headers, method="POST")
    with open_url(request, timeout=timeout) as response:
        try:
            raw = response.read().decode("utf-8")
        except http.client.HTTPException as exc:
            raise urllib.error.URLError("模型响应中断，请检查网络或切换到归档回放") from exc
        content_type = response.headers.get("Content-Type", "")
    if "text/event-stream" in content_type or raw.lstrip().startswith("event:"):
        completed = None
        for line in raw.splitlines():
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            event = json.loads(line[5:].strip())
            if event.get("type") in ("response.completed", "response.failed", "response.incomplete"):
                completed = event.get("response")
        if completed is None:
            raise ValueError("SSE stream ended without a completed response")
        payload = completed
    else:
        payload = json.loads(raw)
    return completion_response(payload) if is_responses else payload
