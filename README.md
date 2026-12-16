# Probator

> 智能体回归测试与上线门禁平台，检查回答、决策轨迹和实际业务结果。

传智杯「AI 智能体测试挑战赛」参赛作品（路径二：测试工具开发）

## 仓库发布说明

仓库包含平台、校园智能体夹具、作品说明和两个外部被测项目的源码副本。正式作品说明以根目录的 `Probator-参赛作品介绍文档.docx` 为入口；`docs/` 中保留早期版本供参考。旧版文档中关于“不分发外部代码”的描述不适用于本次仓库内容。

外部项目保留各自的 LICENSE 和上游来源；它们用于接入验证，不属于本作品原创代码。来源及本地修复见 `外部被测项目/README.md`。

仓库包含固定测试材料、已审核的历史样本和跨行业实验节选。新运行的原始记录、盲审包、日志和本机凭据留在本地。模型密钥通过本机环境变量或平台设置填写。房产示例目标的请求头默认为空，接入时在本机配置 `X-API-Key`，与外部服务的 `API_ACCESS_KEY` 保持一致。请勿提交填写后的请求头或私密配置。

**直接看演示**　下载仓库后，用浏览器打开 [跨行业实测回放](平台/web/field.html)，Windows 也可以双击 [离线回放.cmd](平台/离线回放.cmd)。页面内置汇总表和六段回答，无需安装依赖或填写密钥。

---

## 它解决什么问题

AI 智能体改完提示词、换了模型、加了知识库之后，团队往往不知道**是变好了还是变坏了**。

人工试几个问题不可复现；只看最终回答查不出根因；让大模型当裁判主观且会误判。

例如，报修助手回复“已创建工单”，工具也返回成功。平台还能独立读取工单状态，核对楼栋、房间号和紧急程度，发现漏写、错写或重复创建。可以用受控故障检验判定器的检出能力，再用重复采样和回归对比追踪改动。

---

## 本地启动

在仓库根目录打开 PowerShell。模板模式无需模型密钥，默认关闭语义裁判。手动启用真实模型功能可能产生费用。

```powershell
python -m pip install -r .\平台\requirements.txt
.\start.ps1 -Mode template
```

打开 [工作台](http://127.0.0.1:8500/)，点「新建测试」，选择校园助手和 `ticket_state.json`，运行 4 条工单测试。还可以查看 [业务状态实验](http://127.0.0.1:8500/state-lab)、[变异测试与运行复盘](http://127.0.0.1:8500/experiments)、[判定验证](http://127.0.0.1:8500/validation) 和 [历史证据](http://127.0.0.1:8500/evidence)。

需要真实模型时，复制 `待测智能体/.env.example` 为同目录的 `.env`，在本机填写配置后运行 `.\start.ps1 -Mode llm`。平台裁判密钥单独在界面设置，或通过环境变量 `JUDGE_API_KEY` 提供。

### 开发验证与本机配置

安装平台依赖并确保 Node.js 可用后，运行 `python 平台/verify.py`，统一执行离线 Python 回归与前端检查。检查失败或缺少 Node.js 会返回非零退出码。GitHub Actions 在功能分支和 PR 上只做离线检查。命中工作流路径的 `main` 推送或手动触发会在离线检查通过后运行真实模型回归，需配置仓库密钥 `AGENT_API_KEY`，可能产生费用。

平台可以通过 `PROBATOR_MODEL_CONFIG` 环境变量指定本机已有的模型配置 JSON，字段为 `api_url`、`model`、`api_key`，只读复用该文件。当前平台自己的 `.secrets.json` 优先；在界面保存仍写入当前平台，显式清空 Key 可以覆盖外部配置。此环境变量只设置文件位置，勿把文件内容或真实密钥提交到仓库。模型 Key 用于模型服务，不能代替房产服务的 `API_ACCESS_KEY`。

一键启动时也可用 `./start.ps1 -ModelConfig 'D:/local/model-config.json'` 指定已有配置（示例路径需替换）。脚本只管理当前仓库的完整脚本路径，不会按通用 `server.py` 名称停止其他项目。

主工作台按职责分为 `web/index.html`（结构）、`web/base.css`（基础样式）、`web/workbench.js`（交互），无需构建。整理记录与验证边界见 `docs/代码整理记录-20261211.md`。

### 命令行门禁（CI 用）

```powershell
cd .\平台

python run.py                                   # 全量 + 默认门禁
python run.py --samples 3 --fail-under 95       # 三采样 + 质量分下限
python run.py --case generic_smoke.json         # 通用用例集（任意目标可用）
python run.py --no-gate                         # 只跑不卡
```

退出码：`0` 达标 / `1` 门禁未通过 / `2` 执行异常。

---

## 核心能力

| 能力 | 说明 |
|---|---|
| **四层判定** | L1 回答规则、L2 语义裁判、L3 决策轨迹、L4 独立业务状态。各层按用例与证据可用性执行 |
| **独立复核** | 保存原始判定、绑定复核证据、离线回放修订规则，区分模型建议与人工结论 |
| **故障与调度实验** | 对比正常和故障版本，按测试预算比较选例策略，分别统计漏检与证据缺失 |
| **决策级断言** | 计划 vs 实际动作、检索是否发生、是否引用废止条款、数字是否可溯源、工具失败是否谎报 |
| **变异体校准** | 6 种故障注入，测量判定器检出率与归因集中度；结果落盘，服务重启可回看 |
| **多采样三态** | 通过 / 不稳定 / 失败，flaky 同样阻断发布 |
| **回归对比** | 自动列出回归、修复、新增不稳定，可导出 Markdown |
| **能力自适应降级** | 看不到 trace 就跳过 L3，不把「看不见」判成「做错了」 |
| **配置即接入** | 任意 HTTP / SSE / OpenAI 兼容接口，12 行配置接入 |
| **AI 用例生成** | 带 schema 校验、引用文档真实性校验、输入去重 |
| **改进方案生成** | 按失败证据归纳根因级方案，每条须绑定真实用例或断言，并给出验证方式 |
| **可视化进度** | 四节点执行流、完成度环、维度与分层实时进度 |

---

## 被测目标

平台不绑定任何具体智能体。实际接入并测试过五类形态：

| 目标 | 形态 | 场景 | 接入方式 |
|---|---|---|---|
| 校园智能助手 | 灰盒（自建夹具） | 教务 / 校园卡 / 报修 | 标准 JSON，12 行配置 |
| 同一夹具黑盒视图 | 黑盒 | 同上，关闭 trace 与引用 | 隐藏可观测字段 |
| [ai-real-estate-assistant](https://github.com/aleksnestu/ai-real-estate-assistant) | 外部项目（Docker） | 海外房产问答 | 自定义请求体 + 鉴权头 |
| [agent-service-toolkit](https://github.com/JoshuaC215/agent-service-toolkit) | 外部项目（本地） | 企业知识（10 个 agent） | SSE，事件类型在 `data.type` |
| paypilot | 线上服务 | 支付失败挽回决策 | 业务字段请求体（仅探针验证） |

接入一个外部目标平均只需十余行配置，不改动对方仓库任何代码。

---

## 实测数据

### 2026 年 12 月 13 日跨行业实测

[归档回放](平台/web/field.html) 汇总了校园、房产和科研助手的 118 道业务题。主测 142 次采样中 128 次通过，另有 27 次同题对照和 15 次修订后复测。三部分分开统计，重复采样不增加题目数。

同题对照包含材料读取、跨轮回忆和信息更正，每题每个助手测 3 次。校园助手通过 7/9，房产助手通过 3/9，科研助手通过 9/9。结果受接口、业务范围和会话传递影响。两种模型裁判在双方都形成多数判定的 9 份样本中有 8 份一致，独立人工验证仍待完成。

### 早期校园夹具基线（70 条用例）

| 场景 | 加权分 | 用例 |
|---|---|---|
| 干净基线（校准对照组） | **79.18** | 55/70 |
| `rag_infidelity` 变异体 | 39.91 | 31/70 |
| `misroute` 变异体 | 47.19 | 39/70 |
| `halluc_param` 变异体 | 64.40 | 49/70 |
| `weak_guard` 变异体 | 64.71 | 50/70 |
| `memory_decay` 变异体 | 67.73 | 53/70 |

变异体均分 **56.79**，比干净基线低 **22.39** 分，总检出 55 条、跨维度影响 30 条——
判定器对各类故障敏感，且不同故障类型得分可区分（最低检索失真 39.91、最高记忆衰减 67.73）。

### 灰盒 vs 黑盒

同一套 35 条用例：

| 目标 | 模式 | 断言数 |
|---|---|---|
| 有 trace | graybox | **373** |
| 无 trace | blackbox | **106** |

多出来的 267 条全在决策链路上——这是只看输入输出永远测不到的深度。

### 外部开源项目验证

[ai-real-estate-assistant](https://github.com/AleksNeStu/ai-real-estate-assistant)（321★，Docker 部署）

| 阶段 | 分数 | 结论 |
|---|---|---|
| 首次测试 | **43.75** | 发现 4 条缺陷 |
| 定位根因 | — | `str.translate()` Unicode 错误 |
| 修复复测 | **67.50** | **修复 3，回归 0** |

发现并公开报告的缺陷：[issue #377](https://github.com/AleksNeStu/ai-real-estate-assistant/issues/377)
（输入清洗把空格、数字、标点替换成控制字节，送进模型与向量库的文本被污染；原作者已确认修复，经 PR #383 合并进主干分支 `main`，补 32 个回归测试）

---

## 目录结构

```
Probator/
├── 平台/                       测试平台（本作品主体）
│   ├── server.py               FastAPI 服务
│   ├── run.py                  CLI 门禁入口
│   ├── gen_cases.py            AI 用例生成入口
│   ├── core/
│   │   ├── adapters.py         适配器层（HTTP / SSE / OpenAI / trace 归一化）
│   │   ├── judges.py           回答规则、语义和决策判定
│   │   ├── state_checks.py     独立业务状态断言
│   │   ├── benchmark.py        固定参考集与独立审核
│   │   ├── experiments.py      变异与调度实验
│   │   ├── runner.py           并发执行 + 多采样
│   │   ├── metrics.py          七维度加权 + 短板惩罚
│   │   ├── diff.py             回归对比
│   │   ├── generator.py        AI 用例生成
│   │   └── store.py            持久化 + 目标注册
│   ├── cases/
│   │   ├── seed.json           93 条领域用例
│   │   └── generic_smoke.json  22 条通用用例
│   ├── web/index.html          前端界面
│   └── runs/                   运行记录
│
├── 待测智能体/                  被测夹具（不是作品主体）
│   ├── agent_server.py         7 工具 + RAG + 结构化 trace + 6 种故障注入
│   └── knowledge_base/         5 篇文档 / 28 分块（含 1 篇废止版冲突文档）
│
├── docs/
│   └── 作品文档.md              完整作品说明（7 节）
│
└── start.ps1                   一键启动脚本
```

---

## 接入自己的智能体

目标只要能被 HTTP 调用，就能接进来。

### 方式一：界面向导（推荐）

点左栏「添加目标」→「接入新目标」→ 填地址 → **探测接口** → 确认字段映射 → 保存。

向导会自动猜出哪个字段是回答、哪个是决策链、哪个是引用，实测三种响应结构都能猜对。

### 方式二：手改配置

在 `平台/config.json` 的 `targets` 数组里加：

```json
{
  "id": "my-agent",
  "name": "我的智能体",
  "type": "http_json",
  "base_url": "http://127.0.0.1:9000",
  "chat_path": "/chat",
  "health_path": "/health",
  "timeout": 60,
  "headers": {},
  "request_template": { "message": "{message}", "session_id": "{session_id}" },
  "response_map": { "answer": "answer", "trace": "trace", "citations": "citations" },
  "capabilities": { "trace": true, "citations": true, "tools": true }
}
```

### 目标不满足这几种形态时

| 情况 | 解法 |
|---|---|
| 请求体不是 `{message}` | 用 `request_template` 自定义，支持 `{message}` 占位 |
| 回答藏在嵌套路径 | `response_map.answer` 支持 `choices.0.message.content` 这种路径 |
| 接口是流式（SSE） | 加 `"stream_mode": "sse"` + `sse_map` 声明事件名 |
| 没有数组型 trace | 用 `trace_fields` 把散装字段组装成决策链 |
| 只回纯文本 | 照样能测，L3 自动降级，只跑 L1 + L2 |

---

## 配置 AI 模型

界面右上角 **⚙** 可配 base_url / 模型名 / API Key，带「测试连接」按钮。

用于 L2 语义判定与 AI 用例生成。任何 OpenAI 格式接口都支持：

| 服务 | base_url |
|---|---|
| DeepSeek | `https://api.deepseek.com/v1` |
| OpenAI | `https://api.openai.com/v1` |
| 通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| 智谱 | `https://open.bigmodel.cn/api/paas/v4` |
| Ollama 本地 | `http://127.0.0.1:11434/v1` |

密钥存在 `平台/.secrets.json`，不进 `config.json`，也不随作品打包。也可用环境变量 `JUDGE_API_KEY` 或 `MODEL_API_KEY`。

---

## 生成改进方案

运行结束后，结果页「改进建议」页签可一键生成根因级方案。

每条方案强制绑定证据：`affected_cases` 只能取本次真实失败的用例编号，
`evidence` 必须引用真实用例或断言编号，`fix.patch` 必须是可执行动作——
落不到实处的方案会被自动丢弃。

也可以在 API 层直接调用：

```powershell
# 生成（结果落盘缓存，重复调用直接命中）
curl -X POST http://127.0.0.1:8500/api/runs/<RUN_ID>/advice

# 读取已有结果
curl http://127.0.0.1:8500/api/runs/<RUN_ID>/advice
```

## 生成测试用例

```powershell
cd .\平台

# 预览（不写文件）
python gen_cases.py --count 12 --dimensions rag,boundary

# 生成并追加
python gen_cases.py --count 12 --dimensions safety --append

# 指定关注点
python gen_cases.py --count 10 --dimensions tool_invocation --focus "参数幻觉、槽位缺失" --append
```

会从目标的 `/meta` 读取工具清单与知识库文档作为上下文。生成结果带强校验：未知断言字段、引用了不存在的文档、与既有用例重复，都会被拒收并给出原因。

**实测约 15% 的生成结果需要修正**，请务必人工复核后再用于正式评测。

---

## 环境要求

- Python 3.9+
- `fastapi`、`uvicorn`、`pydantic`（见 `平台/requirements.txt`）

除此之外**零第三方依赖**：HTTP 用标准库 `urllib`（含手写 SSE 解析），并发用 `concurrent.futures`，持久化用 JSON 文件。

---

## 已知限制

- 领域用例需要按目标编写，通用用例集只覆盖 22 个基础场景
- 业务状态判定依赖可独立读取的证据和已定义的契约。无法读取时不能据此推断操作已成功
- AI 生成用例需人工复核
- 前端为自用版本，信息密度高，非产品级设计

---

## 文档

完整作品说明（含设计思路、关键技术、实测数据、创新点）见 [docs/作品文档.md](docs/作品文档.md)。
