# 外部被测项目（两个真实外部目标）

这两个是拿来证明「平台不只测自家夹具」的外部项目副本，**不是作品代码**，没有 `.git`，来自上游开源仓库。
平台侧的接入配置已经写在 `../平台/config.json` 里（`external-real-estate`、`astk-research` 两个 target），换机器需在相同端口启动服务，并自行配置本地鉴权值与平台目标鉴权配置。

---

## 1. ai-real-estate-assistant（房产助手，Docker，8082）

- 上游：<https://github.com/AleksNeStu/ai-real-estate-assistant>（版本 v5.1.5.3，321★）
- 形态：FastAPI + LangChain + ChromaDB，跑在容器里
- 作品里用它跑了「首次测试 43.75 → 定位根因 → 修复 → 复测 67.50」的完整闭环，缺陷已作为 issue #377 提交并被上游 PR #383 合并

### 起服务

```bash
cd 外部被测项目/ai-real-estate-assistant

# 1) 准备 env（本包不带 .env，真实 key 自己填）
cp deploy/compose/.env.example deploy/compose/.env
#    需要填的：DEEPSEEK_API_KEY=<你的 key>
#    必须与平台配置对齐的：API_ACCESS_KEY=REPLACE_WITH_LOCAL_API_ACCESS_KEY   （平台 config 里 X-API-Key 就是它）
#    DEFAULT_PROVIDER=deepseek  DEEPSEEK_MODEL=deepseek-chat  CACHE_ENABLED=false
#    请在本地生成独立的 API_ACCESS_KEY，并将相同值填入本地平台目标鉴权配置。
#    占位符不能直接用于鉴权；实际值仅保存在本地 .env，不要提交。

# 2) 启动（只起 backend + redis，跳过前端）
docker compose -f deploy/compose/docker-compose.ytest.yml --env-file deploy/compose/.env up -d
```

后端落在 `http://127.0.0.1:8082`，健康检查 `/health`，对话 `/api/v1/chat`。

### 本地改动（重要）

`deploy/compose/docker-compose.ytest.yml`、`deploy/compose/.env` 里的配置、以及 `apps/api/utils/sanitization.py` 的修复都是**本地新增/改的，不在上游**：

- `docker-compose.ytest.yml`：只起 backend+redis，端口 8082，并补上官方 quick 配置漏传的 `DEEPSEEK_API_KEY`。
- `sanitization.py`：把 `str.translate()` 的错误用法改成按码点映射，修掉「中文+数字混排时数字被 C1 区吞掉」的缺陷——这就是 issue #377 的修复本体，容器里用只读 volume 挂载覆盖。
  想复现**修复前**的缺陷状态，把 compose 里那条 `sanitization.py` 的 volume 注释掉再重建即可。

---

## 2. agent-service-toolkit（LangGraph 研究助手，8100）

- 上游：<https://github.com/JoshuaC215/agent-service-toolkit>
- 形态：LangGraph + FastAPI，SSE 流式，图入口 `research_assistant`
- 平台里对应 target `astk-research`，走 `stream_mode=sse`，事件类型在 `data.type`

### 起服务

```bash
cd 外部被测项目/agent-service-toolkit

# 1) 准备 env（本包不带 .env）
cp .env.probator.example .env
#    填 COMPATIBLE_API_KEY=<你的 key>

# 2) 装依赖并用 LangGraph dev server 起在 8100
uv sync
langgraph dev --port 8100          # 或 uv run langgraph dev --port 8100
```

接口：`http://127.0.0.1:8100/research-assistant/stream`（SSE）、`/health`。

### 本地改动

只有 `.env` 是本地写的（上游没有这个组合）：走 `openai-compatible` 通道接 DeepSeek，
因为项目内置 DeepSeek 分支用的模型名（deepseek-flash / deepseek-v4-pro）与实际 API 的 `deepseek-chat` 对不上。
所以 `DEFAULT_MODEL=openai-compatible`、`COMPATIBLE_MODEL=deepseek-chat`、`COMPATIBLE_BASE_URL=https://api.deepseek.com/v1`。
代码本身没改。

> 注意：`.env` 里原本有真实 API Key，交接包已剔除，只留 `.env.probator.example`（key 留空）。
