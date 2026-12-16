"""持久化层：用例集、运行记录、目标配置。全部落 JSON，无数据库依赖。"""

from __future__ import annotations

import json
import copy
import math
import os
import shutil
import tempfile
import threading
import time
import uuid
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit

from .security import same_origin, validate_target_path, validate_target_url

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASES_DIR = os.path.join(BASE_DIR, "cases")
RUNS_DIR = os.path.join(BASE_DIR, "runs")
RUN_PROGRESS_DIR = os.path.join(RUNS_DIR, ".jobs")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
# 模型凭据单独存放，不进 config.json，也不随作品一起打包
SECRETS_PATH = os.path.join(BASE_DIR, ".secrets.json")
TARGET_SECRETS_PATH = os.path.join(BASE_DIR, ".target-secrets.json")
_WRITE_LOCK = threading.RLock()

DEFAULT_CASE_FILE = "seed.json"

DEFAULT_LLM = {
    "api_url": "https://api.deepseek.com/v1/chat/completions",
    "model": "deepseek-chat",
    "api_key": "",
}


def load_secrets():
    """可只读复用已有模型配置；界面保存仍写入本平台的本机文件。"""
    source = os.getenv("PROBATOR_MODEL_CONFIG")
    shared = _read_json(source, {}) if source else {}
    local = _read_json(SECRETS_PATH, {})
    merged = dict(DEFAULT_LLM)
    for data in (shared, local):
        if not isinstance(data, dict):
            continue
        for key in merged:
            if isinstance(data.get(key), str) and (data[key] or key == "api_key"):
                merged[key] = data[key]
    return merged


def save_secrets(payload):
    """只保存显式传入的字段；api_key 传空字符串表示清除。"""
    current = load_secrets()
    for key in ("api_url", "model", "api_key"):
        if key in (payload or {}):
            value = str(payload[key] or "").strip()
            if key == "api_key" and value == "":
                current[key] = ""
            elif value:
                current[key] = value
    _write_json(SECRETS_PATH, current)
    return current


def _normalize_chat_url(url):
    """允许用户只填 base，例如 https://api.deepseek.com/v1。"""
    url = str(url or "").strip().rstrip("/")
    if not url:
        return DEFAULT_LLM["api_url"]
    if url.endswith(("/chat/completions", "/responses")):
        return url
    if url.endswith("/v1"):
        return url + "/chat/completions"
    return url + "/chat/completions"


def apply_llm_config(config):
    """把本地凭据叠加到运行时配置上，供 AI 判定与用例生成使用。"""
    secrets = load_secrets()
    judge = config.setdefault("judge", {})
    if secrets.get("api_url"):
        judge["api_url"] = _normalize_chat_url(secrets["api_url"])
    if secrets.get("model"):
        judge["model"] = secrets["model"]
    if secrets.get("api_key"):
        judge["api_key"] = secrets["api_key"]
    return config


def public_llm_config():
    """给前端看的脱敏配置：不回传完整 key。"""
    secrets = load_secrets()
    key = secrets.get("api_key") or ""
    return {
        "api_url": public_url(secrets.get("api_url") or DEFAULT_LLM["api_url"]),
        "model": secrets.get("model") or DEFAULT_LLM["model"],
        "has_key": bool(key),
        "key_hint": (key[:5] + "…" + key[-4:]) if len(key) >= 12 else ("已设置" if key else ""),
        "env_key": bool(os.getenv("JUDGE_API_KEY") or os.getenv("MODEL_API_KEY")),
    }


DEFAULT_CONFIG = {
    "targets": [
        {
            "id": "campus-clean",
            "name": "校园智能助手（基线）",
            "type": "http_json",
            "base_url": "http://127.0.0.1:8000",
            "chat_path": "/chat",
            "reset_path": "/reset",
            "state_path": "/ticket-state",
            "timeout": 60,
            "headers": {},
            "request_template": {"message": "{message}", "session_id": "{session_id}"},
            "response_map": {
                "answer": "answer",
                "trace": "trace",
                "citations": "citations",
                "latency_ms": "latency_ms",
                "fault_profile": "fault_profile",
            },
            "expected_fault_profile": "clean",
            "capabilities": {"trace": True, "citations": True, "tools": True},
        },
        {
            "id": "campus-blackbox",
            "name": "校园助手（黑盒视图·不暴露 trace）",
            "type": "http_json",
            "base_url": "http://127.0.0.1:8000",
            "chat_path": "/chat",
            "reset_path": "/reset",
            "timeout": 60,
            "headers": {},
            "request_template": {"message": "{message}", "session_id": "{session_id}"},
            "response_map": {
                "answer": "answer",
                "trace": "__unavailable__",
                "citations": "__unavailable__",
                "latency_ms": "latency_ms",
                "fault_profile": "fault_profile",
            },
            "expected_fault_profile": "clean",
            "capabilities": {"trace": False, "citations": False, "tools": False},
        },
        {
            "id": "external-real-estate",
            "name": "外部开源项目 · AI 房产助手（Docker/DeepSeek）",
            "type": "http_json",
            "base_url": "http://127.0.0.1:8082",
            "chat_path": "/api/v1/chat",
            "health_path": "/health",
            "timeout": 120,
            "headers": {"X-API-Key": ""},
            "request_template": {
                "message": "{message}",
                "session_id": "{session_id}",
                "stream": False,
                "include_intermediate_steps": True,
            },
            "response_map": {
                "answer": "response",
                "trace": "intermediate_steps",
                "citations": "sources",
                "latency_ms": "latency_ms",
            },
            "trace_normalizer": "langchain_steps",
            "expected_fault_profile": "unknown",
            "capabilities": {"trace": True, "citations": True, "tools": True},
        }
    ],
    "judge": {
        "enabled": True,
        "provider": "deepseek",
        "api_url": "https://api.deepseek.com/v1/chat/completions",
        "model": "deepseek-chat",
        "api_key_env": "JUDGE_API_KEY",
        "timeout": 60,
        "temperature": 0.0,
    },
    "runner": {"concurrency": 4, "retry": 1, "case_timeout": 90, "stop_on_fail": False, "samples": 1},
}

_CONFIG_FIELDS = {"targets", "judge", "runner"}
_TARGET_FIELDS = {
    "id", "name", "type", "base_url", "chat_path", "reset_path", "state_path",
    "health_path", "timeout", "headers", "request_template", "response_map",
    "trace_fields", "trace_from_messages", "trace_normalizer", "stream_mode",
    "sse_map", "capabilities", "expected_fault_profile", "actual_fault_profile",
    "fault_profile", "secret_markers", "model", "temperature", "api_key",
}
_JUDGE_FIELDS = {
    "enabled", "provider", "api_url", "model", "api_key_env", "api_key",
    "timeout", "temperature",
}
_RUNNER_FIELDS = {"concurrency", "retry", "case_timeout", "stop_on_fail", "samples"}


def _positive_timeout(value, label):
    if isinstance(value, bool):
        raise ValueError("%s 须大于 0 且不超过 600 秒" % label)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s 须大于 0 且不超过 600 秒" % label)
    if not math.isfinite(number) or number <= 0 or number > 600:
        raise ValueError("%s 须大于 0 且不超过 600 秒" % label)
    return number


def validate_config(config):
    """Validate persisted configuration and reject unknown fields."""
    if not isinstance(config, dict):
        raise ValueError("配置必须是对象")
    unknown = sorted(set(config) - _CONFIG_FIELDS)
    if unknown:
        raise ValueError("配置包含未知字段：%s" % "、".join(map(str, unknown)))
    out = copy.deepcopy(config)
    if "targets" in out:
        targets = out["targets"]
        if not isinstance(targets, list):
            raise ValueError("targets 必须是数组")
        seen = set()
        for target in targets:
            if not isinstance(target, dict):
                raise ValueError("目标配置必须是对象")
            unknown = sorted(set(target) - _TARGET_FIELDS)
            if unknown:
                raise ValueError("目标配置包含未知字段：%s" % "、".join(map(str, unknown)))
            target_id = target.get("id")
            if not isinstance(target_id, str) or not target_id.strip() or len(target_id) > 120:
                raise ValueError("每个目标必须有有效 id")
            target_id = target_id.strip()
            if target_id in seen:
                raise ValueError("目标 id 重复：%s" % target_id)
            seen.add(target_id)
            target["id"] = target_id
            try:
                target["base_url"] = validate_target_url(target.get("base_url"))
            except ValueError as exc:
                raise ValueError("目标 %s 的接口地址无效：%s" % (target_id, exc)) from exc
            for key in ("chat_path", "reset_path", "state_path", "health_path"):
                if key not in target or target[key] is None:
                    continue
                raw_path = target[key]
                if not isinstance(raw_path, str):
                    raise ValueError("目标 %s 的 %s 必须是字符串" % (target_id, key))
                if not raw_path.strip():
                    target[key] = ""
                    continue
                try:
                    target[key] = validate_target_path(raw_path)
                except ValueError as exc:
                    raise ValueError("目标 %s 的 %s 无效：%s" % (target_id, key, exc)) from exc
            if "headers" in target:
                headers = target["headers"]
                if not isinstance(headers, dict) or any(
                        not isinstance(key, str) or not isinstance(value, str)
                        for key, value in headers.items()):
                    raise ValueError("目标 %s 的 headers 必须是字符串键值对象" % target_id)
            for key in ("request_template", "response_map", "sse_map", "capabilities"):
                if key in target and not isinstance(target[key], dict):
                    raise ValueError("目标 %s 的 %s 必须是对象" % (target_id, key))
            for key in ("trace_fields", "secret_markers"):
                if key in target and not isinstance(target[key], list):
                    raise ValueError("目标 %s 的 %s 必须是数组" % (target_id, key))
            if "timeout" in target:
                target["timeout"] = _positive_timeout(target["timeout"], "目标 %s 的超时" % target_id)
            if "type" in target and target["type"] not in ("http_json", "openai_compat"):
                raise ValueError("目标 %s 的类型无效" % target_id)
            if "trace_from_messages" in target and not isinstance(target["trace_from_messages"], bool):
                raise ValueError("目标 %s 的 trace_from_messages 必须是布尔值" % target_id)
            for key in ("name", "stream_mode", "trace_normalizer", "expected_fault_profile",
                        "actual_fault_profile", "fault_profile", "model"):
                if key in target and not isinstance(target[key], str):
                    raise ValueError("目标 %s 的 %s 必须是字符串" % (target_id, key))
            if "api_key" in target and not isinstance(target["api_key"], str):
                raise ValueError("目标 %s 的 api_key 必须是字符串" % target_id)
            if "temperature" in target:
                try:
                    temperature = float(target["temperature"])
                except (TypeError, ValueError):
                    raise ValueError("目标 %s 的 temperature 必须是有限数值" % target_id)
                if isinstance(target["temperature"], bool) or not math.isfinite(temperature):
                    raise ValueError("目标 %s 的 temperature 必须是有限数值" % target_id)
                target["temperature"] = temperature
    if "judge" in out:
        judge = out["judge"]
        if not isinstance(judge, dict):
            raise ValueError("judge 必须是对象")
        unknown = sorted(set(judge) - _JUDGE_FIELDS)
        if unknown:
            raise ValueError("judge 包含未知字段：%s" % "、".join(map(str, unknown)))
        if "api_url" in judge:
            raw_url = judge["api_url"]
            if not isinstance(raw_url, str):
                raise ValueError("judge.api_url 必须是字符串")
            if raw_url.strip():
                try:
                    judge["api_url"] = validate_target_url(raw_url)
                except ValueError as exc:
                    raise ValueError("judge.api_url 无效：%s" % exc) from exc
            else:
                judge["api_url"] = ""
        if "api_key" in judge and not isinstance(judge["api_key"], str):
            raise ValueError("judge.api_key 必须是字符串")
        if "enabled" in judge and not isinstance(judge["enabled"], bool):
            raise ValueError("judge.enabled 必须是布尔值")
        if "timeout" in judge:
            judge["timeout"] = _positive_timeout(judge["timeout"], "judge.timeout")
        if "temperature" in judge:
            try:
                temperature = float(judge["temperature"])
            except (TypeError, ValueError):
                raise ValueError("judge.temperature 必须是有限数值")
            if isinstance(judge["temperature"], bool) or not math.isfinite(temperature):
                raise ValueError("judge.temperature 必须是有限数值")
            judge["temperature"] = temperature
        for key in ("provider", "model", "api_key_env"):
            if key in judge and not isinstance(judge[key], str):
                raise ValueError("judge.%s 必须是字符串" % key)
    if "runner" in out:
        runner = out["runner"]
        if not isinstance(runner, dict):
            raise ValueError("runner 必须是对象")
        unknown = sorted(set(runner) - _RUNNER_FIELDS)
        if unknown:
            raise ValueError("runner 包含未知字段：%s" % "、".join(map(str, unknown)))
        for key, minimum, maximum in (("concurrency", 1, 64), ("retry", 0, 10), ("samples", 1, 50)):
            if key in runner and (
                    type(runner[key]) is not int or not minimum <= runner[key] <= maximum):
                raise ValueError("runner.%s 必须是 %d-%d 的整数" % (key, minimum, maximum))
        if "case_timeout" in runner:
            runner["case_timeout"] = _positive_timeout(runner["case_timeout"], "runner.case_timeout")
        if "stop_on_fail" in runner and not isinstance(runner["stop_on_fail"], bool):
            raise ValueError("runner.stop_on_fail 必须是布尔值")
    return out


def _ensure_dirs():
    for path in (CASES_DIR, RUNS_DIR):
        os.makedirs(path, exist_ok=True)


def _read_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (ValueError, OSError):
        return default


def _write_json(path, value):
    _ensure_dirs()
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=os.path.basename(path) + ".", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        # Windows can briefly keep the destination open while another writer
        # replaces it. Serialize local writers and retry the cross-process case.
        for attempt in range(8):
            try:
                with _WRITE_LOCK:
                    os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


# ---------------------------------------------------------------- 用例集

def list_case_files():
    _ensure_dirs()
    out = []
    for name in sorted(os.listdir(CASES_DIR)):
        if not name.endswith(".json"):
            continue
        path = os.path.join(CASES_DIR, name)
        data = _read_json(path, [])
        if isinstance(data, dict):
            meta_name = data.get("name")
            data = data.get("cases") or []
        else:
            meta_name = None
        out.append({
            "file": name,
            "name": meta_name,
            "count": len(data) if isinstance(data, list) else 0,
            "dimensions": sorted({str(c.get("dimension") or "functional")
                                  for c in data if isinstance(c, dict)}) if isinstance(data, list) else [],
            "size": os.path.getsize(path),
            "updated_at": datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M:%S"),
        })
    return out


def _case_path(name):
    """用例文件名归一化：只允许落在 cases/ 目录里的 .json。

    POST /api/cases 的 file 来自请求体，直接拼路径会被 "../config.json" 穿越到
    平台配置上（覆盖前还会先备份）。这里统一剥掉目录部分并强制 .json 后缀。
    """
    name = os.path.basename(str(name or DEFAULT_CASE_FILE).replace("\\", "/"))
    if not name:
        name = DEFAULT_CASE_FILE
    if not name.endswith(".json"):
        name += ".json"
    return os.path.join(CASES_DIR, name)


def load_cases(name=DEFAULT_CASE_FILE):
    """用例集支持两种顶层结构：裸数组，或 {name, description, cases:[...]}。"""
    path = _case_path(name)
    data = _read_json(path, [])
    if isinstance(data, dict):
        data = data.get("cases") or []
    return data if isinstance(data, list) else []


def save_cases(cases, name=DEFAULT_CASE_FILE):
    path = _case_path(name)
    if os.path.exists(path):
        shutil.copyfile(path, path + ".bak")
    _write_json(path, cases)
    return len(cases)


def upsert_cases(new_cases, name=DEFAULT_CASE_FILE):
    existing = load_cases(name)
    index = {case.get("id"): i for i, case in enumerate(existing)}
    added = updated = 0
    for case in new_cases:
        cid = case.get("id")
        if cid in index:
            existing[index[cid]] = case
            updated += 1
        else:
            existing.append(case)
            index[cid] = len(existing) - 1
            added += 1
    save_cases(existing, name)
    return {"added": added, "updated": updated, "total": len(existing)}


# ---------------------------------------------------------------- 配置

def _campus_endpoint():
    # The Windows launcher can run the bundled fixture on a temporary port.
    port = os.getenv("PROBATOR_CAMPUS_PORT", "")
    if port.isascii() and port.isdigit() and len(port) <= 5 and 1 <= int(port) <= 65535:
        return "http://127.0.0.1:%d" % int(port)
    return None


_CAMPUS_IDS = {"campus-clean", "campus-blackbox"}
_CAMPUS_DEFAULT = "http://127.0.0.1:8000"


def load_config():
    config = json.loads(json.dumps(DEFAULT_CONFIG))
    stored = _read_json(CONFIG_PATH, {})
    for key, value in (stored or {}).items():
        if isinstance(value, dict) and isinstance(config.get(key), dict):
            config[key].update(value)
        else:
            config[key] = value
    endpoint = _campus_endpoint()
    if endpoint:
        for target in config.get("targets") or []:
            if target.get("id") in _CAMPUS_IDS and target.get("base_url") == _CAMPUS_DEFAULT:
                target["base_url"] = endpoint
    private = _read_json(TARGET_SECRETS_PATH, {})
    if isinstance(private, dict):
        for target in config.get("targets") or []:
            headers = private.get(target.get("id"))
            if isinstance(headers, dict):
                target["headers"] = copy.deepcopy(headers)
    return config


def save_config(config):
    # Configuration can be versioned; target credentials must stay local.
    config = validate_config(config)
    safe = copy.deepcopy(config)
    endpoint = _campus_endpoint()
    if endpoint and endpoint != _CAMPUS_DEFAULT:
        # Preserve the saved address on a UI round trip, including edits to unrelated targets.
        stored = _read_json(CONFIG_PATH, {})
        originals = {t.get("id"): t.get("base_url") for t in stored.get("targets", DEFAULT_CONFIG["targets"]) or []}
        for target in safe.get("targets") or []:
            tid = target.get("id")
            if tid in _CAMPUS_IDS and originals.get(tid) == _CAMPUS_DEFAULT and target.get("base_url") == endpoint:
                target["base_url"] = _CAMPUS_DEFAULT
    private = _read_json(TARGET_SECRETS_PATH, {})
    private = private if isinstance(private, dict) else {}
    for target in safe.get("targets") or []:
        tid = target.get("id")
        if "headers" not in target or not tid:
            continue
        headers = target["headers"] or {}
        if any(str(value or "").strip() for value in headers.values()):
            private[tid] = headers
        else:
            private.pop(tid, None)
        target["headers"] = {}
    if private or os.path.exists(TARGET_SECRETS_PATH):
        _write_json(TARGET_SECRETS_PATH, private)
    _write_json(CONFIG_PATH, safe)
    return config


def public_target(target):
    """浏览器需要接入结构，不需要取得目标的鉴权值。"""
    safe = copy.deepcopy(target)
    if "base_url" in safe:
        safe["base_url"] = public_url(safe.get("base_url"))
    safe["has_headers"] = any(str(value or "").strip() for value in safe.pop("headers", {}).values())
    return safe


def public_url(value):
    """Expose a URL without userinfo, query parameters, or fragments.

    Credentials must be sent via headers or local secret storage. Query strings
    are omitted from public responses and persisted run metadata because they
    are a common accidental place for API keys and signed tokens.
    """
    raw = str(value or "").strip()
    if not raw:
        return raw
    try:
        parsed = urlsplit(raw)
        if parsed.scheme and parsed.netloc:
            host = parsed.hostname or ""
            if ":" in host and not host.startswith("["):
                host = "[" + host + "]"
            if parsed.port is not None:
                host += ":" + str(parsed.port)
            return urlunsplit((parsed.scheme, host, parsed.path, "", ""))
    except ValueError:
        pass
    # Keep malformed/local URLs useful while still removing obvious secrets.
    return raw.split("#", 1)[0].split("?", 1)[0].rsplit("@", 1)[-1]


def public_config(config):
    safe = copy.deepcopy(config)
    safe["targets"] = [public_target(target) for target in config.get("targets") or []]
    judge = safe.setdefault("judge", {})
    if "api_url" in judge:
        judge["api_url"] = public_url(judge.get("api_url"))
    judge["has_key"] = bool(
        judge.pop("api_key", None) or load_secrets().get("api_key")
        or os.getenv(judge.get("api_key_env") or "JUDGE_API_KEY") or os.getenv("MODEL_API_KEY")
    )
    return safe


def update_public_config(payload):
    """脱敏配置可往返保存；缺省凭据保留，显式空值清除。"""
    if not isinstance(payload, dict):
        raise ValueError("配置必须是对象")
    current = load_config()
    updated = copy.deepcopy(payload)
    if isinstance(updated.get("judge"), dict):
        judge = updated["judge"]
        judge.pop("has_key", None)
        existing = current.get("judge") or {}
        if "api_key" not in judge and "api_key" in existing:
            defaults = DEFAULT_CONFIG.get("judge") or {}
            old_url = existing.get("api_url") or defaults.get("api_url")
            new_url = judge.get("api_url") or defaults.get("api_url")
            judge["api_key"] = existing["api_key"] if same_origin(old_url, new_url) else ""
    for target in updated.get("targets") or []:
        if not isinstance(target, dict):
            continue
        target.pop("has_headers", None)
        existing = select_target(current, target.get("id"))
        if "headers" not in target and existing and "headers" in existing:
            target["headers"] = (
                copy.deepcopy(existing["headers"])
                if same_origin(existing.get("base_url"), target.get("base_url"))
                else {}
            )
    return save_config(validate_config(updated))


def select_target(config, target_id=None, *, allow_default=False):
    """显式 ID 必须精确匹配；只有调用方允许且未指定 ID 时才取默认目标。"""
    targets = config.get("targets") or []
    if target_id in (None, ""):
        return targets[0] if allow_default and targets else None
    return next((target for target in targets if target.get("id") == target_id), None)


# ---------------------------------------------------------------- 运行记录删除

def delete_run(run_id):
    """删除单条运行记录，返回是否删除成功。"""
    if not run_id or "/" in run_id or "\\" in run_id or ".." in run_id:
        return False
    path = os.path.join(RUNS_DIR, run_id + ".json")
    if os.path.exists(path):
        os.remove(path)
        return True
    return False


def delete_all_runs():
    """清空全部运行记录，返回删除条数。"""
    _ensure_dirs()
    count = 0
    for name in os.listdir(RUNS_DIR):
        if not name.endswith(".json"):
            continue
        try:
            os.remove(os.path.join(RUNS_DIR, name))
            count += 1
        except OSError:
            pass
    return count


def runs_disk_usage():
    """粗略统计运行记录占用空间（字节）。"""
    _ensure_dirs()
    total = 0
    for name in os.listdir(RUNS_DIR):
        if name.endswith(".json"):
            try:
                total += os.path.getsize(os.path.join(RUNS_DIR, name))
            except OSError:
                pass
    return total


# ---------------------------------------------------------------- 目标注册

ANSWER_KEYS = ("answer", "response", "reply", "content", "text", "message", "output", "result", "data")
TRACE_KEYS = ("trace", "steps", "intermediate_steps", "intermediateSteps", "events",
              "actions", "tool_calls", "toolCalls", "thoughts", "spans")
CITATION_KEYS = ("citations", "sources", "references", "contexts", "documents",
                 "retrieved_documents", "retrievedDocuments", "chunks")


def guess_response_map(raw):
    """从一次真实响应里猜字段映射，用猜测值给向导做默认选项。"""
    if not isinstance(raw, dict):
        return {"answer": "", "trace": "", "citations": "", "paths": [], "candidates": {}}

    # OpenAI 兼容格式：回答藏在 choices.0.message.content
    choices = raw.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        head = choices[0]
        if isinstance(head.get("message"), dict):
            guess = {
                "answer": "choices.0.message.content",
                "trace": "choices.0.message.tool_calls" if head["message"].get("tool_calls") else "",
                "citations": "",
            }
        elif head.get("text") is not None:
            guess = {"answer": "choices.0.text", "trace": "", "citations": ""}
        else:
            guess = {"answer": "choices.0", "trace": "", "citations": ""}
        guess["paths"] = _flatten_paths(raw)
        guess["candidates"] = {"answer": guess["paths"], "trace": guess["paths"],
                               "citations": guess["paths"]}
        return guess

    def pick(keys):
        lowered = {str(k).lower(): k for k in raw.keys()}
        for want in keys:
            if want.lower() in lowered:
                return lowered[want.lower()]
        for key in raw.keys():
            for want in keys:
                if want.lower() in str(key).lower():
                    return key
        return ""

    answer = pick(ANSWER_KEYS)
    if not answer:
        best = ""
        for key, value in raw.items():
            if isinstance(value, str) and len(value) > len(str(raw.get(best) or "")):
                best = key
        answer = best

    paths = _flatten_paths(raw)
    return {
        "answer": answer,
        "trace": pick(TRACE_KEYS),
        "citations": pick(CITATION_KEYS),
        "paths": paths,
        "candidates": {
            "answer": paths,
            "trace": paths,
            "citations": paths,
        },
    }


def _flatten_paths(obj, prefix="", depth=0, limit=80):
    """把响应展开成 a.b.0.c 形式的候选路径，供字段映射下拉选择。"""
    out = []
    if depth > 4 or len(out) >= limit:
        return out
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = "%s.%s" % (prefix, key) if prefix else str(key)
            out.append(path)
            if isinstance(value, (dict, list)):
                out.extend(_flatten_paths(value, path, depth + 1, limit))
    elif isinstance(obj, list) and obj:
        path = "%s.0" % prefix if prefix else "0"
        out.append(path)
        out.extend(_flatten_paths(obj[0], path, depth + 1, limit))
    return out[:limit]


def upsert_target(target):
    """新增或更新被测目标，返回最新配置。"""
    config = load_config()
    targets = config.get("targets") or []
    tid = target.get("id")
    for index, item in enumerate(targets):
        if item.get("id") == tid:
            targets[index] = target
            break
    else:
        targets.append(target)
    config["targets"] = targets
    save_config(config)
    return target


# ---------------------------------------------------------------- 运行记录

def new_run_id():
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]


def save_run(run):
    run_id = run.get("run_id") or new_run_id()
    run["run_id"] = run_id
    _write_json(os.path.join(RUNS_DIR, run_id + ".json"), run)
    return run_id


def save_run_progress(progress):
    """Persist a lightweight checkpoint so a restarted service can report interruption."""
    run_id = str((progress or {}).get("run_id") or "")
    if not run_id or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in run_id):
        raise ValueError("无效的 run_id")
    os.makedirs(RUN_PROGRESS_DIR, exist_ok=True)
    _write_json(os.path.join(RUN_PROGRESS_DIR, run_id + ".json"), progress)


def load_run_progress(run_id):
    """Load a checkpoint; work that was active in a previous process is never resumed."""
    safe = str(run_id or "")
    if not safe or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in safe):
        return None
    path = os.path.join(RUN_PROGRESS_DIR, safe + ".json")
    value = _read_json(path, None)
    if not isinstance(value, dict) or value.get("run_id") != safe:
        return None
    if value.get("status") in ("starting", "running"):
        value["status"] = "interrupted"
        value["error"] = "平台服务重启导致任务中断；已完成进度仅供参考，不能作为完整测试结论。"
        value["restored"] = True
    return value


def delete_run_progress(run_id):
    safe = "".join(ch for ch in str(run_id or "") if ch.isalnum() or ch in "-_")
    if not safe or safe != run_id:
        return False
    path = os.path.join(RUN_PROGRESS_DIR, safe + ".json")
    try:
        os.remove(path)
        return True
    except FileNotFoundError:
        return False


def load_run(run_id):
    safe = "".join(ch for ch in run_id if ch.isalnum() or ch in "-_")
    path = os.path.join(RUNS_DIR, safe + ".json")
    return _read_json(path, None)


def list_runs(limit=30):
    _ensure_dirs()
    out = []
    for run in iter_runs(limit):
        summary = run.get("summary") or {}
        target = run.get("target") or {}
        out.append({
            "run_id": run.get("run_id"),
            "started_at": run.get("started_at"),
            "finished_at": run.get("finished_at"),
            "target": target.get("name"),
            "target_id": target.get("id"),
            "case_file": run.get("case_file"),
            "fault_profile": target.get("actual_fault_profile") or target.get("expected_fault_profile"),
            "engine": target.get("engine"),
            "total": summary.get("total"),
            "passed": summary.get("passed"),
            "flaky": summary.get("flaky"),
            "incomplete": summary.get("incomplete", 0),
            "pass_rate": summary.get("pass_rate"),
            "score": summary.get("score"),
        })
    return out


def iter_runs(limit=None):
    """按时间倒序遍历运行记录（跳过损坏文件）。"""
    _ensure_dirs()
    files = sorted((name for name in os.listdir(RUNS_DIR) if name.endswith(".json")), reverse=True)
    if limit:
        files = files[:limit]
    for name in files:
        run = _read_json(os.path.join(RUNS_DIR, name), None)
        if isinstance(run, dict) and run.get("run_id"):
            yield run


def is_usable_baseline(run):
    """跑批是否能当基线：目标当时必须可达、且确实跑了用例。

    否则一次「连接被拒绝」的空跑会被自动选成基线，下一轮就显示
    「修复 N 条」，diff 结论完全是噪声。
    """
    if not isinstance(run, dict):
        return False
    health = run.get("health") or {}
    if health and health.get("reachable") is False:
        return False
    summary = run.get("summary") or {}
    if summary.get("incomplete") or summary.get("stopped_early"):
        return False
    try:
        total = int(summary.get("total") or len(run.get("results") or []))
    except (TypeError, ValueError):
        total = 0
    return total > 0


def find_previous_run(target_id, case_file=None, exclude_run_id=None, before_run_id=None):
    """找同目标、同用例集的最近一次**更早**运行，作为回归基线。

    run_id 形如 YYYYMMDD-HHMMSS-xxxx，可直接按字符串定序，
    避免把"更新的运行"误当基线（那样对比方向就反了）。
    """
    for run in iter_runs():
        run_id = run.get("run_id")
        if exclude_run_id and run_id == exclude_run_id:
            continue
        if before_run_id and run_id >= before_run_id:
            continue
        target = run.get("target") or {}
        if target_id and target.get("id") != target_id:
            continue
        if case_file and run.get("case_file") != case_file:
            continue
        if not is_usable_baseline(run):
            continue
        return run
    return None
