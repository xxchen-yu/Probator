"""Shared model transport: Chat Completions and Responses, including tool calls."""
import json
import urllib.request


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
    is_responses = str(url).rstrip("/").endswith("/responses")
    wire = responses_body(body) if is_responses else body
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    request = urllib.request.Request(url, data=json.dumps(wire, ensure_ascii=False).encode("utf-8"),
                                     headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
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
