"""AgentTestHub 平台服务（FastAPI）。

启动：
    python server.py            # 默认 http://127.0.0.1:8500

职责：用例集管理、目标健康探测、异步执行、进度推送、报告与运行记录读取。
"""

from __future__ import annotations

import json
import hashlib
import hmac
import math
import os
import secrets as secrets_mod
import sys
import threading
import time
import uuid
from typing import Any, Dict, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from core import audit as audit_mod, calibration, compare as compare_mod, coverage as coverage_mod, diff, evidence as evidence_mod, metrics, reduce as reduce_mod, relations, runner, stability as stability_mod, store
from core.adapters import AdapterError, _dig, build_adapter
from core import reviews, benchmark, connection, state_lab
from core.security import redact, same_origin, validate_target_path, validate_target_url
from api_reviews import (
    case_reviews,
    export_case_review,
    replay_case_review,
    router as reviews_router,
    save_case_review,
    save_case_revision,
)
from api_experiments import router as experiments_router
from api_benchmarks import (
    benchmark_evaluate,
    benchmark_label_history,
    benchmark_labels,
    benchmark_overview,
    benchmark_packet,
    benchmark_relations,
    benchmark_report,
    benchmark_scenario,
    router as benchmark_router,
)

app = FastAPI(title="AgentTestHub", version="1.0", description="AI 智能体质量保障平台")
app.include_router(benchmark_router)
app.include_router(experiments_router)
app.include_router(reviews_router)

# 可选的本机令牌：设置环境变量 PLATFORM_TOKEN 后，/api 与页面需要请求头
# X-Platform-Token，或先通过 /auth/login 换取独立签名会话 Cookie。
# 默认不设 = 与旧行为一致（只绑定 127.0.0.1 时足够）。
# 平台默认只监听 127.0.0.1；一旦改成 0.0.0.0 或放到内网，必须同时设置 PLATFORM_TOKEN。
PLATFORM_TOKEN = os.getenv("PLATFORM_TOKEN", "").strip()
PLATFORM_SESSION_COOKIE = "platform_session"
PLATFORM_SESSION_TTL = 12 * 60 * 60


def _token_matches(value):
    if not PLATFORM_TOKEN or not isinstance(value, str) or not value:
        return False
    return hmac.compare_digest(value.encode("utf-8"), PLATFORM_TOKEN.encode("utf-8"))


def _session_signature(payload):
    return hmac.new(
        PLATFORM_TOKEN.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _new_session_cookie():
    expires = str(int(time.time()) + PLATFORM_SESSION_TTL)
    payload = "%s.%s" % (expires, secrets_mod.token_urlsafe(24))
    return "%s.%s" % (payload, _session_signature(payload))


def _valid_session_cookie(value):
    if not PLATFORM_TOKEN or not isinstance(value, str):
        return False
    parts = value.split(".")
    if len(parts) != 3:
        return False
    expires, nonce, signature = parts
    if not nonce or not expires.isascii() or not expires.isdigit() or len(expires) > 16:
        return False
    payload = "%s.%s" % (expires, nonce)
    expected = _session_signature(payload).encode("utf-8")
    if not hmac.compare_digest(signature.encode("utf-8"), expected):
        return False
    return int(expires) >= int(time.time())


def _public_token_path(path):
    if path in ("/health", "/auth/login", "/auth/session"):
        return True
    return path.startswith("/static/") and not path.lower().endswith(".html")


def _safe_next_path(value):
    raw = str(value or "/")
    if not raw.startswith("/") or raw.startswith("//") or "\\" in raw or any(ch in raw for ch in "\r\n"):
        return "/"
    return raw


def _login_page(status_code=401):
    markup = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Probator · 访问验证</title>
<style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f4f6f9;color:#171e2b;font:15px/1.6 -apple-system,"Segoe UI",sans-serif}
main{width:min(420px,calc(100% - 32px));background:#fff;border:1px solid #dce2eb;border-radius:14px;padding:28px;box-shadow:0 12px 35px rgba(30,50,90,.08)}
h1{margin:0 0 8px;font-size:22px}p{margin:0 0 18px;color:#505c70}
label{display:block;font-weight:600;margin-bottom:6px}input{box-sizing:border-box;width:100%;padding:10px 12px;border:1px solid #cfd7e5;border-radius:8px;font:inherit}
button{margin-top:14px;width:100%;padding:10px 14px;border:0;border-radius:8px;background:#2f6bed;color:#fff;font:inherit;font-weight:600;cursor:pointer}
#msg{min-height:24px;margin-top:10px;color:#a52323}
</style>
</head>
<body>
<main>
<h1>Probator 访问验证</h1>
<p>请输入平台管理员提供的访问令牌。令牌只用于验证，不会被写入页面 Cookie。</p>
<form id="loginForm">
<label for="token">访问令牌</label>
<input id="token" type="password" autocomplete="current-password" autofocus required>
<button type="submit">进入平台</button>
<div id="msg" role="alert"></div>
</form>
</main>
<script>
document.getElementById('loginForm').addEventListener('submit', async function(event){
  event.preventDefault();
  var message = document.getElementById('msg');
  message.textContent = '正在验证…';
  try {
    var response = await fetch('/auth/session', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({token: document.getElementById('token').value, next: location.pathname + location.search})
    });
    var data = {};
    try { data = await response.json(); } catch (ignore) {}
    if (!response.ok) {
      message.textContent = data.detail || '令牌无效';
      return;
    }
    location.assign(data.next || '/');
  } catch (error) {
    message.textContent = '验证请求失败，请确认平台服务可用';
  }
});
</script>
</body>
</html>"""
    return HTMLResponse(
        markup,
        status_code=status_code,
        headers={
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
        },
    )


@app.middleware("http")
async def _token_guard(request, call_next):
    path = request.url.path
    if PLATFORM_TOKEN and not _public_token_path(path):
        supplied = request.headers.get("X-Platform-Token")
        if not _token_matches(supplied) and not _valid_session_cookie(request.cookies.get(PLATFORM_SESSION_COOKIE)):
            if request.method in ("GET", "HEAD") and not path.startswith("/api"):
                return _login_page()
            return PlainTextResponse("unauthorized", status_code=401)
    return await call_next(request)


WEB_DIR = os.path.join(BASE_DIR, "web")
if os.path.isdir(WEB_DIR):
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


def _require_target(config, target_id=None, *, allow_default=False, status_code=404):
    target = store.select_target(config, target_id, allow_default=allow_default)
    if target is None:
        raise HTTPException(status_code=status_code, detail="被测目标不存在或未配置，请重新选择")
    return target


# ---------------------------------------------------------------- 页面

@app.get("/health")
def platform_health():
    return {"service": "probator", "status": "ok", "instance": os.getenv("PROBATOR_INSTANCE", "")}


@app.get("/auth/login", response_class=HTMLResponse)
def login_page():
    if not PLATFORM_TOKEN:
        return HTMLResponse('<p>平台未启用访问令牌。<a href="/">进入平台</a></p>')
    return _login_page(status_code=200)


@app.post("/auth/session")
def create_platform_session(request: Request, payload: Dict[str, Any] = Body(default={})):
    if not PLATFORM_TOKEN:
        return {"ok": True, "next": "/"}
    payload = payload if isinstance(payload, dict) else {}
    if not _token_matches(payload.get("token")):
        raise HTTPException(status_code=401, detail="访问令牌无效")
    response = JSONResponse({"ok": True, "next": _safe_next_path(payload.get("next"))})
    response.set_cookie(
        PLATFORM_SESSION_COOKIE,
        _new_session_cookie(),
        max_age=PLATFORM_SESSION_TTL,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        path="/",
    )
    return response


@app.get("/", response_class=HTMLResponse)
def index():
    path = os.path.join(WEB_DIR, "index.html")
    if not os.path.exists(path):
        return HTMLResponse("<h1>前端未就绪</h1>", status_code=500)
    with open(path, "r", encoding="utf-8") as file:
        # 无构建步骤；禁用页面缓存，以便刷新后获取新的静态资源版本。
        return HTMLResponse(
            file.read(),
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )


# ---------------------------------------------------------------- 元信息

@app.get("/evidence", response_class=HTMLResponse)
def evidence_page():
    with open(os.path.join(WEB_DIR, "evidence.html"), encoding="utf-8") as source:
        return HTMLResponse(source.read(), headers={"Cache-Control": "no-store"})


@app.get("/api/evidence")
def evidence_data():
    return evidence_mod.collect()


@app.get("/api/evidence/artifacts/{name}")
def evidence_artifact(name: str):
    path = evidence_mod.artifact_path(name)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="证据文件不存在")
    return FileResponse(str(path), filename=path.name)


@app.get("/experiments", response_class=HTMLResponse)
def experiments_page():
    return FileResponse(os.path.join(WEB_DIR, "experiments.html"),
                        headers={"Cache-Control": "no-store"})


@app.get("/state-lab", response_class=HTMLResponse)
def state_lab_page():
    return FileResponse(os.path.join(WEB_DIR, "state-lab.html"),
                        headers={"Cache-Control": "no-store"})


@app.post("/api/state-lab/run")
def run_state_lab(payload: Dict[str, Any] = Body(...)):
    model = payload.get("model", False)
    if type(model) is not bool or set(payload) - {"disable", "budget", "model"}:
        raise HTTPException(status_code=422, detail="实验参数无效")
    config = None
    if model:
        config = store.apply_llm_config(store.load_config())
        config["judge"]["timeout"] = 15
    try:
        return state_lab.run(payload.get("disable", "duplicate"), payload.get("budget", 7), config)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/validation", response_class=HTMLResponse)
def validation_page():
    return FileResponse(os.path.join(WEB_DIR, "validation.html"),
                        headers={"Cache-Control": "no-store"})


@app.get("/api/runs/{run_id}/coverage")
def run_coverage(run_id: str):
    run = store.load_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return coverage_mod.measure(run)


RELATION_JOBS = {}
_RELATION_CANCELS = {}
_RELATION_LOCK = threading.Lock()


@app.get("/api/relations/suites")
def relation_suites():
    return {"suites": relations.list_suites()}


@app.get("/api/relations/jobs")
def relation_history():
    jobs = relations.list_jobs()
    for job in jobs:
        if job["status"] in ("running", "cancelling") and job["job_id"] not in RELATION_JOBS:
            job["status"] = "interrupted"
    return {"jobs": jobs}


@app.post("/api/relations/suites")
def save_relation_suite(payload: Dict[str, Any] = Body(...)):
    try:
        return relations.save_suite(payload.get("suite"), payload.get("file"), payload.get("expected_sha256"))
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/relations/assess")
def assess_relations(payload: Dict[str, Any] = Body(...)):
    """静态评估当前目标适配器与关系套件，不向被测 Agent 发送请求。"""
    target = _require_target(store.load_config(), payload.get("target_id"))
    try:
        suite = payload.get("suite_definition") if "suite_definition" in payload else relations.load_suite(payload.get("suite", "campus.json"))
        return relations.assess_suite(target, suite)
    except (ValueError, OSError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/relations/jobs/{job_id}/regressions")
def relation_regression(job_id: str, payload: Dict[str, Any] = Body(default={})):
    state = RELATION_JOBS.get(job_id) or relations.load_job(job_id)
    if not state or not state.get("result"):
        raise HTTPException(status_code=404, detail="没有已完成的关系测试结果")
    try:
        suite = relations.regression_suite(state["result"], payload.get("relation_ids"))
        suite["source_job_id"] = job_id
        return relations.save_suite(suite)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/relations/jobs")
def start_relations(payload: Dict[str, Any] = Body(...)):
    target = _require_target(store.load_config(), payload.get("target_id"))
    try:
        suite = payload.get("suite_definition") if "suite_definition" in payload else relations.load_suite(payload.get("suite", "campus.json"))
        relations.validate_suite(suite)
        if "relation_ids" in payload:
            ids = payload["relation_ids"]
            known = {r["id"] for r in suite["relations"]}
            if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or i not in known for i in ids):
                raise ValueError("须选择有效的关系ID")
            suite = dict(suite, relations=[r for r in suite["relations"] if r["id"] in ids])
        samples = payload.get("samples", 3)
        if type(samples) is not int or not 1 <= samples <= 5:
            raise ValueError("重复次数须为1至5的整数")
    except (ValueError, OSError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    job_id = "rel-" + uuid.uuid4().hex[:12]
    state = {"status": "running", "done": 0, "total": len(suite["relations"]) * samples, "result": None,
             "created_at": time.time(), "target": {"id": target.get("id"), "name": target.get("name")},
             "suite": suite.get("title"), "requests": 0}
    cancel = threading.Event()
    with _RELATION_LOCK:
        if any(j.get("status") in ("running", "cancelling") for j in RELATION_JOBS.values()):
            raise HTTPException(status_code=409, detail="已有关系测试运行中，请等待完成")
        RELATION_JOBS[job_id] = state
        _RELATION_CANCELS[job_id] = cancel
        relations.save_job(job_id, state)
    def worker():
        try:
            result = relations.run_relations(target, suite, samples=samples, progress=state, cancelled=cancel.is_set)
            state["result"] = result
            state["status"] = "cancelled" if result.get("cancelled") else "finished"
            state["result_sha256"] = relations.suite_hash(result)
        except Exception as exc:
            state.update(status="failed", error="%s: %s" % (type(exc).__name__, exc))
        finally:
            state["finished_at"] = time.time()
            relations.save_job(job_id, state)
            with _RELATION_LOCK:
                _RELATION_CANCELS.pop(job_id, None)
    threading.Thread(target=worker, name=job_id, daemon=True).start()
    return {"job_id": job_id, "total": state["total"]}


@app.post("/api/relations/jobs/{job_id}/cancel")
def cancel_relations(job_id: str):
    with _RELATION_LOCK:
        state = RELATION_JOBS.get(job_id)
        cancel = _RELATION_CANCELS.get(job_id)
        if not state or not cancel or state.get("status") not in ("running", "cancelling"):
            raise HTTPException(status_code=409, detail="任务已结束或不在当前服务中执行")
        cancel.set()
        state["status"] = "cancelling"
    return {"status": "cancelling", "message": "当前请求结束后停止后续探针，已完成证据将保留"}


@app.get("/api/relations/jobs/{job_id}")
def relation_progress(job_id: str):
    state = RELATION_JOBS.get(job_id) or relations.load_job(job_id)
    if state is None:
        raise HTTPException(status_code=404, detail="关系测试不存在")
    if job_id not in RELATION_JOBS and state.get("status") in ("running", "cancelling"):
        state = dict(state, status="interrupted", error="服务重启使任务中断，不能作为完成结果")
    return state

def _default_judge(config):
    # A template launch defaults to local checks. An explicit UI choice still wins.
    return os.getenv("ANSWER_MODE", "").strip().lower() != "template" and bool((config.get("judge") or {}).get("enabled"))


@app.get("/api/meta")
def get_meta():
    config = store.load_config()
    store.apply_llm_config(config)
    return {
        "dimensions": [
            {"key": key, "label": value["label"], "weight": value["weight"]}
            for key, value in metrics.DIMENSIONS.items()
        ],
        "layers": metrics.LAYER_LABELS,
        "case_files": store.list_case_files(),
        "targets": [store.public_target(target) for target in config.get("targets") or []],
        "runner": config.get("runner") or {},
        "judge_enabled": _default_judge(config),
        "llm": store.public_llm_config(),
    }


# ---------------------------------------------------------------- 用例集

@app.get("/api/cases")
def get_cases(file: str = Query(default=store.DEFAULT_CASE_FILE)):
    cases = store.load_cases(file)
    return {"file": file, "cases": cases, "count": len(cases)}


@app.post("/api/cases")
def post_cases(payload: Dict[str, Any] = Body(...)):
    cases = payload.get("cases") or []
    file = payload.get("file") or store.DEFAULT_CASE_FILE
    if not isinstance(cases, list):
        raise HTTPException(status_code=400, detail="cases 必须是数组")
    total = store.save_cases(cases, file)
    return {"saved": total, "file": file}


@app.post("/api/cases/upsert")
def post_cases_upsert(payload: Dict[str, Any] = Body(...)):
    result = store.upsert_cases(payload.get("cases") or [], payload.get("file") or store.DEFAULT_CASE_FILE)
    return result


@app.post("/api/cases/generate")
def generate_cases_api(payload: Dict[str, Any] = Body(default={})):
    """AI 生成用例：返回通过校验的用例与被拒清单，不落盘。"""
    from core import generator

    payload = payload or {}
    config = store.load_config()
    store.apply_llm_config(config)

    target = _require_target(config, payload.get("target_id"), allow_default=True)

    existing = store.load_cases(payload.get("case_file") or store.DEFAULT_CASE_FILE)

    # 目标能力上下文：能拿到 /meta 就带上，拿不到也能生成
    meta = None
    if target:
        try:
            adapter = build_adapter(target)
            base = str(adapter.cfg.get("base_url") or "").rstrip("/")
            status, raw, _, _ = adapter._request(
                base + str(target.get("meta_path") or "/meta"), None, method="GET")
            if status == 200 and raw:
                meta = json.loads(raw)
        except Exception:  # noqa: BLE001
            meta = None

    dimensions = payload.get("dimensions") or ["functional"]
    try:
        accepted, rejected, _ = generator.generate_cases(
            meta, existing, config,
            count=int(payload.get("count") or 10),
            dimensions=dimensions,
            focus=payload.get("focus") or None,
            prefix=payload.get("prefix") or "G",
        )
    except generator.GeneratorError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return {
        "accepted": accepted,
        "rejected": rejected,
        "count": len(accepted),
        "rejected_count": len(rejected),
        "has_meta": bool(meta),
        "target": (target or {}).get("name"),
    }


# ---------------------------------------------------------------- 配置与目标

@app.get("/api/config")
def get_config():
    return store.public_config(store.load_config())


@app.post("/api/config")
def post_config(payload: Dict[str, Any] = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="配置必须是对象")
    try:
        updated = store.update_public_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return store.public_config(updated)


# ---------------------------------------------------------------- AI 模型设置

@app.get("/api/config/llm")
def get_llm_config():
    return store.public_llm_config()


@app.post("/api/config/llm")
def set_llm_config(payload: Dict[str, Any] = Body(...)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是对象")
    cleaned = dict(payload)
    raw_url = cleaned.get("api_url")
    if raw_url is not None and str(raw_url).strip():
        try:
            cleaned["api_url"] = validate_target_url(raw_url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="模型接口地址无效：%s" % exc) from exc
    store.save_secrets(cleaned)
    return {"saved": True, **store.public_llm_config()}


@app.post("/api/config/llm/test")
def test_llm_config(payload: Dict[str, Any] = Body(default={})):
    """用当前（或临时传入的）配置发一次最小请求，验证地址与密钥可用。"""
    import urllib.error

    payload = payload if isinstance(payload, dict) else {}
    secrets = store.load_secrets()
    try:
        saved_url = store._normalize_chat_url(validate_target_url(
            secrets.get("api_url") or store.DEFAULT_LLM["api_url"]))
    except ValueError as exc:
        return {"ok": False, "error": "已保存的接口地址无效：%s" % exc}
    raw_url = payload.get("api_url")
    if raw_url not in (None, ""):
        if not isinstance(raw_url, str):
            return {"ok": False, "error": "接口地址必须是字符串"}
        try:
            api_url = store._normalize_chat_url(validate_target_url(raw_url))
        except ValueError as exc:
            return {"ok": False, "error": "接口地址无效：%s" % exc}
    else:
        api_url = saved_url
    explicit_key = str(payload.get("api_key") or "").strip()
    reusable = same_origin(api_url, saved_url)
    if not reusable and not explicit_key:
        return {"ok": False, "error": "更换接口地址测试时必须重新填写 API Key"}
    model = payload.get("model") or secrets.get("model")
    fallback_key = (
        secrets.get("api_key") or os.getenv("JUDGE_API_KEY") or os.getenv("MODEL_API_KEY")
    ) if reusable else ""
    api_key = explicit_key or fallback_key
    if not api_key:
        return {"ok": False, "error": "未填写 API Key"}

    body = {
        "model": model,
        "temperature": 0,
        "max_tokens": 8,
        "messages": [{"role": "user", "content": "只回复两个字：可用"}],
    }
    from core.model_api import request_model
    started = time.perf_counter()
    try:
        parsed = request_model(api_url, body, api_key, timeout=30)
        latency = round((time.perf_counter() - started) * 1000, 2)
        try:
            reply = (parsed.get("choices") or [{}])[0].get("message", {}).get("content", "")
        except ValueError:
            reply = ""
        return {"ok": bool(reply), "latency_ms": latency, "model": model,
                "api_url": store.public_url(api_url), "reply": (reply or "").strip()[:40]}
    except urllib.error.HTTPError as exc:
        detail = redact(exc.read().decode("utf-8", errors="replace")[:300], (api_key,))
        return {"ok": False, "status_code": exc.code,
                "error": "接口返回 %s：%s" % (exc.code, detail)}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "error": "连接失败（%s）" % type(exc).__name__}


def _target_timeout(value):
    """Validate timeouts before constructing adapters or starting background work."""
    raw = 60 if value in (None, "") else value
    try:
        timeout = float(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="超时须大于 0 且不超过 600 秒")
    if not math.isfinite(timeout) or timeout <= 0 or timeout > 600:
        raise HTTPException(status_code=400, detail="超时须大于 0 且不超过 600 秒")
    return timeout


def _target_headers(payload):
    """保存目标时的请求头：显式传入优先，OpenAI 兼容接口可复用已保存的密钥。"""
    raw_headers = (payload or {}).get("headers") or {}
    if not isinstance(raw_headers, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in raw_headers.items()):
        raise HTTPException(status_code=400, detail="请求头须为字符串键值对象")
    headers = dict(raw_headers)
    if (payload or {}).get("use_llm_key") and not any(k.lower() == "authorization" for k in headers):
        saved_config = store.load_secrets()
        try:
            target_url = validate_target_url((payload or {}).get("base_url"))
            saved_url = validate_target_url(saved_config.get("api_url"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="复用模型密钥时必须提供有效的同源接口地址") from exc
        if not same_origin(target_url, saved_url):
            raise HTTPException(status_code=400, detail="复用模型密钥时目标接口必须与已配置模型同源")
        saved = (saved_config.get("api_key")
                 or os.getenv("JUDGE_API_KEY") or os.getenv("MODEL_API_KEY"))
        if saved:
            headers["Authorization"] = "Bearer " + saved
    return headers


def _apply_preset(payload):
    """按接口类型生成请求模板：OpenAI 兼容接口的请求体与自定义接口完全不同。"""
    preset = str(payload.get("preset") or "").strip().lower()
    if preset != "openai":
        return (payload.get("request_template")
                or {"message": "{message}", "session_id": "{session_id}"})
    secrets = store.load_secrets()
    model = str(payload.get("model") or secrets.get("model") or "deepseek-chat")
    return {
        "model": model,
        "messages": [{"role": "user", "content": "{message}"}],
        "stream": False,
        "temperature": 0.2,
    }


@app.post("/api/targets/probe")
def probe_target(payload: Dict[str, Any] = Body(default={})):
    """接入向导：用一条真实消息探测目标，回传原始响应与猜测的字段映射。"""
    payload = payload or {}
    try:
        base_url = validate_target_url(payload.get("base_url"))
        chat_path = validate_target_path(payload.get("chat_path") or "/chat")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not base_url:
        return {"ok": False, "error": "请填写接口地址"}

    temp = {
        "id": "probe",
        "name": "probe",
        "type": "http_json",
        "base_url": base_url,
        "chat_path": chat_path,
        "timeout": _target_timeout(payload.get("timeout")),
        "headers": _target_headers(payload),
        "request_template": _apply_preset(payload),
        "response_map": payload.get("response_map") or {},
        "capabilities": payload.get("capabilities") or {},
    }
    try:
        adapter = build_adapter(temp)
        resp = adapter.chat(payload.get("message") or "你好，请简单介绍一下你自己。", "probe-target")
    except AdapterError as exc:
        return {"ok": False, "error": redact(str(exc), ())}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "探测失败（%s）" % type(exc).__name__}

    raw = resp.get("raw") or {}
    if not isinstance(raw, dict):
        raw = {"_raw": raw}
    guess = store.guess_response_map(raw)
    # 用猜出来的路径回取回答，避免默认映射取不到值
    answer_text = _dig(raw, guess.get("answer"), "") if guess.get("answer") else resp.get("answer")
    if isinstance(answer_text, (dict, list)):
        answer_text = json.dumps(answer_text, ensure_ascii=False)
    preview = json.dumps(raw, ensure_ascii=False, default=str)
    return {
        "ok": bool(resp.get("status_code") == 200 and raw),
        "status_code": resp.get("status_code"),
        "latency_ms": resp.get("latency_ms"),
        "error": resp.get("error"),
        "answer": str(answer_text or "")[:400],
        "trace_count": len(resp.get("trace") or []),
        "citation_count": len(resp.get("citations") or []),
        "raw_keys": list(raw.keys()),
        "paths": guess.get("paths") or list(raw.keys()),
        "raw_preview": preview[:1600],
        "guess": guess,
    }


@app.post("/api/targets")
def create_target(payload: Dict[str, Any] = Body(default={})):
    """保存新接入的目标。"""
    payload = payload or {}
    try:
        base_url = validate_target_url(payload.get("base_url"))
        chat_path = validate_target_path(payload.get("chat_path") or "/chat")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    mapping = payload.get("response_map") or {}
    answer_field = str(mapping.get("answer") or "").strip()
    if not base_url:
        raise HTTPException(status_code=400, detail="缺少接口地址")
    if not answer_field:
        raise HTTPException(status_code=400, detail="必须指定哪个字段是回答内容")

    tid = str(payload.get("id") or "").strip()
    if not tid:
        tid = "custom-" + uuid.uuid4().hex[:6]

    trace_field = str(mapping.get("trace") or "").strip()
    citation_field = str(mapping.get("citations") or "").strip()
    trace_fields = payload.get("trace_fields") or []

    target = {
        "id": tid,
        "name": str(payload.get("name") or tid).strip(),
        "type": "http_json",
        "base_url": base_url.rstrip("/"),
        "chat_path": chat_path if chat_path.startswith("/") else "/" + chat_path,
        "timeout": _target_timeout(payload.get("timeout")),
        "headers": _target_headers(payload),
        "request_template": _apply_preset(payload),
        "response_map": {
            "answer": answer_field,
            "trace": trace_field,
            "citations": citation_field,
            "latency_ms": str(mapping.get("latency_ms") or ""),
            "engine": str(mapping.get("engine") or ""),
            "fault_profile": str(mapping.get("fault_profile") or ""),
        },
        "trace_normalizer": payload.get("trace_normalizer") or "",
        "stream_mode": str(payload.get("stream_mode") or ""),
        "sse_map": payload.get("sse_map") or {},
        # 用户能选到 trace / 引用 字段，才认为具备相应能力
        "capabilities": {
            "trace": bool(trace_field) or bool(trace_fields) or bool(payload.get("stream_mode")),
            "citations": bool(citation_field),
            "tools": bool(trace_field),
        },
        "expected_fault_profile": "unknown",
    }
    if trace_fields:
        target["trace_fields"] = trace_fields

    health_path = str(payload.get("health_path") or "").strip()
    if health_path:
        target["health_path"] = health_path
    elif str(payload.get("preset") or "").lower() == "openai":
        # OpenAI 兼容服务通常没有 /health，显式声明"不探测"，避免被误判成离线
        target["health_path"] = ""

    store.upsert_target(target)
    return {"saved": True, "target": store.public_target(target)}


@app.get("/api/targets/health")
def target_health(target_id: Optional[str] = Query(default=None)):
    config = store.load_config()
    target = _require_target(config, target_id, allow_default=True)
    try:
        adapter = build_adapter(target)
        adapter.timeout = min(float(adapter.timeout), 5)
        health = adapter.health()
    except AdapterError as exc:
        return {"target": target.get("name"), "reachable": False, "error": str(exc)}
    return {"target": target.get("name"), "id": target.get("id"), **health}


@app.post("/api/targets/{target_id}/check")
def check_target_connection(target_id: str):
    target = _require_target(store.load_config(), target_id)
    return connection.check(target)


# ---------------------------------------------------------------- 执行

@app.post("/api/run")
def post_run(payload: Dict[str, Any] = Body(default={})):
    config = store.load_config()
    store.apply_llm_config(config)
    target = _require_target(config, payload.get("target_id"), allow_default=True, status_code=400)

    file = payload.get("case_file") or store.DEFAULT_CASE_FILE
    cases = store.load_cases(file)
    if payload.get("case_ids"):
        wanted = set(payload["case_ids"])
        cases = [c for c in cases if c.get("id") in wanted]
    if payload.get("dimensions"):
        wanted_dims = set(payload["dimensions"])
        cases = [c for c in cases if c.get("dimension") in wanted_dims]
    if not cases:
        raise HTTPException(status_code=400, detail="没有可执行的用例")

    if payload.get("concurrency"):
        config.setdefault("runner", {})["concurrency"] = int(payload["concurrency"])
    if payload.get("samples"):
        config.setdefault("runner", {})["samples"] = int(payload["samples"])

    use_judge = payload.get("use_judge")
    if use_judge is None:
        use_judge = _default_judge(config)

    run_id, _ = runner.start_background_run(target, cases, config,
                                                   use_judge=bool(use_judge), case_file=file)
    return {"run_id": run_id, "total": len(cases), "use_judge": bool(use_judge)}


@app.get("/api/run/{run_id}/progress")
def run_progress(run_id: str):
    progress = runner.get_progress(run_id)
    if not progress:
        run = store.load_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="运行记录不存在")
        return {"run_id": run_id, "status": "finished", "done": run["summary"]["total"],
                "total": run["summary"]["total"], "summary": run["summary"]}
    return progress


# ---------------------------------------------------------------- 变异体校准

CALIBRATION = {}


@app.get("/api/calibrate/profiles")
def calibration_profiles():
    return {"profiles": calibration.PROFILE_SPECS}


@app.post("/api/calibrate")
def start_calibration(payload: Dict[str, Any] = Body(default={})):
    """依次跑完所有故障模式，产出检出率 / 误报率矩阵。"""
    payload = payload or {}
    config = store.load_config()
    store.apply_llm_config(config)

    target = _require_target(config, payload.get("target_id"), allow_default=True)

    case_file = payload.get("case_file") or store.DEFAULT_CASE_FILE
    cases = store.load_cases(case_file)
    if not cases:
        raise HTTPException(status_code=400, detail="用例集为空")

    limit = payload.get("limit")
    if limit:
        try:
            cases = calibration.stratified_sample(cases, max(1, int(limit)))
        except (TypeError, ValueError):
            pass

    profiles = payload.get("profiles") or None
    calib_id = "calib-" + uuid.uuid4().hex[:8]
    progress = {"status": "starting", "done": 0, "total": len(calibration.PROFILE_SPECS),
                "rows": [], "result": None, "current": ""}
    CALIBRATION[calib_id] = progress

    def worker():
        try:
            calibration.run_calibration(target, cases, config, profiles=profiles,
                                        progress=progress, run_id=calib_id)
        except Exception as exc:  # noqa: BLE001
            progress["status"] = "failed"
            progress["error"] = "%s: %s" % (type(exc).__name__, exc)

    threading.Thread(target=worker, daemon=True).start()
    return {"calibration_id": calib_id, "cases": len(cases),
            "profiles": len(calibration.PROFILE_SPECS)}


@app.get("/api/calibrate/latest")
def calibration_latest():
    """返回最近一次落盘的校准结果，供界面回看。"""
    snapshot = calibration.latest_snapshot()
    if not snapshot:
        raise HTTPException(status_code=404, detail="还没有校准记录")

    result = calibration.add_rates(snapshot.get("result") or {})
    return {
        "status": result and "finished" or snapshot.get("status"),
        "rows": result.get("rows") or snapshot.get("rows") or [],
        "summary": result.get("summary") or {},
        "target": snapshot.get("target"),
        "case_total": snapshot.get("case_total"),
        "done": snapshot.get("done"),
        "total": snapshot.get("total"),
        "restored": True,
    }


@app.get("/api/calibrate/{calib_id}/progress")
def calibration_progress(calib_id: str):
    """先查内存，再查落盘快照——服务重启后仍能读到上次结果。"""
    if not calibration.valid_snapshot_id(calib_id):
        raise HTTPException(status_code=404, detail="校准任务不存在")
    state = CALIBRATION.get(calib_id)
    if state:
        return state

    snapshot = calibration.load_snapshot(calib_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail="校准任务不存在")
    snapshot["restored"] = True
    if snapshot.get("result"):
        snapshot["result"] = calibration.add_rates(snapshot["result"])
    if snapshot.get("status") == "running":
        snapshot["status"] = "interrupted"
        snapshot["error"] = "服务重启导致校准中断，已完成 %d/%d 个变异体" % (
            snapshot.get("done") or 0, snapshot.get("total") or 0)
    return snapshot


@app.get("/api/audit")
def audit_api(file: str = Query(default=store.DEFAULT_CASE_FILE)):
    """用例集体检：覆盖矩阵 + 质量问题 + 缺口清单（静态分析）。"""
    cases = store.load_cases(file)
    if not cases:
        raise HTTPException(status_code=404, detail="用例集为空：%s" % file)
    result = audit_mod.audit_cases(cases)
    result["file"] = file
    return result


@app.post("/api/compare")
def compare_api(payload: Dict[str, Any] = Body(...)):
    """多运行横向对比：同一套用例打多个目标/版本，出排行与维度矩阵。"""
    ids = [str(item) for item in (payload or {}).get("run_ids") or [] if item]
    if len(ids) < 2:
        raise HTTPException(status_code=400, detail="至少需要两个 run_id")
    runs = [store.load_run(run_id) for run_id in ids]
    missing = [run_id for run_id, run in zip(ids, runs) if not run]
    if missing:
        raise HTTPException(status_code=404, detail="找不到运行记录：%s" % "、".join(missing))
    result = compare_mod.compare_runs(runs)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("reason") or "对比失败")
    return result


# ---------------------------------------------------------------- 最小化 / 稳定性

MINIMIZE_JOBS = {}
STABILITY_JOBS = {}


def _cases_of_run(run):
    cases = run.get("case_snapshot")
    if cases is None:
        cases = store.load_cases(run.get("case_file") or store.DEFAULT_CASE_FILE)
    return {item.get("id"): item for item in cases}


@app.post("/api/minimize")
def start_minimize(payload: Dict[str, Any] = Body(...)):
    """把一条失败用例缩到仍能复现的最短输入（后台任务）。"""
    payload = payload or {}
    run = store.load_run(payload.get("run_id")) if payload.get("run_id") else None
    if not run:
        raise HTTPException(status_code=404, detail="找不到运行记录")
    case = _cases_of_run(run).get(payload.get("case_id"))
    if not case:
        raise HTTPException(status_code=404, detail="该运行里没有这条用例")

    config = store.load_config()
    store.apply_llm_config(config)
    target = _require_target(config, (run.get("target") or {}).get("id"))

    job_id = "min-" + uuid.uuid4().hex[:8]
    job = {"status": "running", "result": None, "error": None, "case_id": case.get("id")}
    MINIMIZE_JOBS[job_id] = job

    def worker():
        try:
            job["result"] = reduce_mod.minimize(case, target, config)
            job["status"] = "finished"
        except Exception as exc:  # noqa: BLE001 后台任务不能把异常抛给主线程
            job["status"] = "failed"
            job["error"] = "%s: %s" % (type(exc).__name__, exc)

    threading.Thread(target=worker, daemon=True).start()
    return {"job_id": job_id, "case_id": case.get("id")}


@app.get("/api/minimize/{job_id}")
def minimize_progress(job_id: str):
    job = MINIMIZE_JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="找不到任务")
    return job


@app.post("/api/stability")
def start_stability(payload: Dict[str, Any] = Body(default={})):
    """对已落盘响应重复判定，统计断言翻转率（后台任务）。"""
    payload = payload or {}
    run = store.load_run(payload.get("run_id")) if payload.get("run_id") else None
    if not run:
        raise HTTPException(status_code=404, detail="找不到运行记录")
    config = store.load_config()
    store.apply_llm_config(config)
    try:
        limit = max(int(payload.get("limit") or 12), 1)
    except (TypeError, ValueError):
        limit = 12
    try:
        repeats = max(int(payload.get("repeats") or 3), 2)
    except (TypeError, ValueError):
        repeats = 3

    job_id = "stab-" + uuid.uuid4().hex[:8]
    job = {"status": "running", "result": None, "error": None, "run_id": run.get("run_id")}
    STABILITY_JOBS[job_id] = job

    def worker():
        try:
            cases = _cases_of_run(run)
            results = []
            for record in run.get("results") or []:
                if len(results) >= limit:
                    break
                case = cases.get(record.get("id"))
                response = record.get("response")
                if not case or not response:
                    continue
                replay_config = dict(config, _capabilities=(run.get("provenance") or {}).get("capabilities") or {})
                item = stability_mod.stability_of_case(case, response, replay_config, repeats=repeats)
                item["case_id"] = record.get("id")
                results.append(item)
            job["result"] = stability_mod.summarize(results)
            job["status"] = "finished"
        except Exception as exc:  # noqa: BLE001
            job["status"] = "failed"
            job["error"] = "%s: %s" % (type(exc).__name__, exc)

    threading.Thread(target=worker, daemon=True).start()
    return {"job_id": job_id, "repeats": repeats, "limit": limit}


@app.get("/api/stability/{job_id}")
def stability_progress(job_id: str):
    job = STABILITY_JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="找不到任务")
    return job


@app.get("/api/runs")
def get_runs(limit: int = Query(default=30, ge=1, le=200)):
    return {
        "runs": store.list_runs(limit),
        "disk_bytes": store.runs_disk_usage(),
    }


@app.delete("/api/runs")
def clear_runs():
    """清空全部运行记录。"""
    removed = store.delete_all_runs()
    return {"removed": removed}


@app.delete("/api/runs/{run_id}")
def remove_run(run_id: str):
    ok = store.delete_run(run_id)
    if not ok:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return {"removed": 1, "run_id": run_id}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    run = store.load_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return run


@app.get("/api/runs/{run_id}/markdown", response_class=PlainTextResponse)
def get_run_markdown(run_id: str):
    run = store.load_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return metrics.to_markdown(run)


@app.get("/api/runs/{run_id}/advice")
def get_run_advice(run_id: str):
    """读取已生成的改进方案（不触发模型调用）。"""
    run = store.load_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    from core import advisor

    cached = advisor.load_advice(store.RUNS_DIR, run_id)
    if cached is None:
        return {"cached": False, "advice": [], "rejected": [], "evidence_count": 0}
    payload = dict(cached)
    payload["cached"] = True
    return payload


@app.post("/api/runs/{run_id}/advice")
def post_run_advice(run_id: str, payload: Dict[str, Any] = Body(default={})):
    """基于该次运行的失败证据生成改进方案，结果落盘缓存。"""
    run = store.load_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="运行记录不存在")

    from core import advisor
    from core.llm import LLMError

    payload = payload or {}
    if not payload.get("force"):
        cached = advisor.load_advice(store.RUNS_DIR, run_id)
        if cached is not None:
            cached["cached"] = True
            return cached

    config = store.load_config()
    store.apply_llm_config(config)
    try:
        data = advisor.generate_advice(run, config,
                                       max_items=int(payload.get("max_items") or 6))
    except LLMError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    advisor.save_advice(store.RUNS_DIR, run_id, data)
    result = dict(data)
    result["cached"] = False
    return result


@app.get("/api/runs/{run_id}/diff")
def get_run_diff(run_id: str, base: Optional[str] = Query(default=None)):
    """与基线运行对比。base 省略时自动取同目标、同用例集的上一轮。"""
    head = store.load_run(run_id)
    if not head:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    target_id = (head.get("target") or {}).get("id")
    if base:
        base_run = store.load_run(base)
        if not base_run:
            raise HTTPException(status_code=404, detail="基线运行不存在")
    else:
        base_run = store.find_previous_run(target_id, head.get("case_file"), exclude_run_id=run_id, before_run_id=run_id)
    if not base_run:
        return {"available": False, "reason": "没有可对比的历史运行"}
    result = diff.compare(base_run, head)
    result["available"] = True
    return result


@app.get("/api/runs/{run_id}/diff/markdown", response_class=PlainTextResponse)
def get_run_diff_markdown(run_id: str, base: Optional[str] = Query(default=None)):
    head = store.load_run(run_id)
    if not head:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    base_run = store.load_run(base) if base else store.find_previous_run(
        (head.get("target") or {}).get("id"), head.get("case_file"), exclude_run_id=run_id, before_run_id=run_id)
    if not base_run:
        return "没有可对比的历史运行"
    return diff.render_markdown(diff.compare(base_run, head))


@app.get("/api/dimensions")
def get_dimensions():
    return {"dimensions": [{"key": k, "label": v["label"], "weight": v["weight"]}
                           for k, v in metrics.DIMENSIONS.items()]}


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PLATFORM_PORT", "8500"))
    print("AgentTestHub 平台：http://127.0.0.1:%d" % port)
    print("被测目标：%s" % ", ".join(t.get("name", "") for t in store.load_config().get("targets") or []))
    uvicorn.run(app, host=os.getenv("PLATFORM_HOST", "127.0.0.1"), port=port, log_level="info")
