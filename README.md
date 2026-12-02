# 尺屿纸艺·折页短单压机班次排程

制版员按班次分钟换模、走台、交样，逾时单交下一班处理。

尺屿纸艺的 8 人打样组共用一台手压机，短单在同一班次交样。打样员登记纸材试折和夹具试条，制版员按交样时限、压次预算及换模耗时调度单工位。

- 近似纸厚的折页可能因槽宽和回弹不符而卡页。
- 工位同时消耗当班分钟和每套夹具的压次余额。

**上游** 试折轮廓、夹具压次余额和短单交样时限

**下游** 制版员按班次分钟换模、走台、交样，逾时单交下一班处理。

## 业务接口

| 模块 | 接口 |
|---|---|
| 试折轮廓与短单工票 | `GET /api/datasets` 查询，`POST /api/datasets` 按内容哈希登记 CSV |
| 单压机班次计划 | `POST /api/runs` 提交异步计算，`GET /api/runs/{id}` 读取状态、结果和指标 |
| 交样可行性 | `GET /api/domain/crease-press-board/{run_id}` 提供下游结构化数据，`GET /api/runs/{id}/csv` 导出明细 |
| 换模与走台班次表 | `POST /api/runs/{id}/review` 复核签发，`GET /api/runs/{id}/handoff.csv` 导出已签发项目 |
| 批次留验选参与模型版本 | `POST /api/family/selection-jobs` 实测配对逐批留验选参、`POST /api/family/selection-jobs/{id}/retry` 失败重试；`GET/POST /api/family/pairs` 实测配对；`GET /api/family/batches`、`POST /api/family/batches/{batch_id}/seal` 纸批封存；`GET /api/family/model-versions`、`/active`、`POST /api/family/model-versions/{id}/promote` 复验换版 |
| 审计 | `GET /api/audit` 读取导入、计算、签发、退回、选参与换版记录 |

## 模型与输入

**Affinity Propagation 消息传递聚类与单工位排产**

按机械允差标准化五个截面量，以负平方距离迭代消息，选择真实试条作代表。在同族且满足逐列允差的候选夹具中对照剩余压次和交样时限。任务按业务优先级和时限进入单机序列，换模占用对应夹具的调机分钟，续用夹具免调机。每压次两分钟。运行重新规划本班；消息传递未收敛时停止签发。

| CSV 字段 | 含义 | 格式 |
|---|---|---|
| `sample_id` | 记录编号 | text |
| `split` | 用途 | 历史试条 / 夹具 / 待排单 |
| `thickness` | 纸叠厚度 mm | 0.1–3 |
| `channel` | 槽宽 mm | 0.2–8 |
| `depth` | 压线深度 mm | 0.05–2 |
| `rebound` | 折后回弹 ° | 1–65 |
| `offset` | 折脊偏移 mm | 0–2 |
| `presses` | 夹具压次余额或短单压次 | 1–60 · 可空 |
| `priority` | 短单优先级 | 1–5 · 可空 |
| `setup` | 换模分钟，仅夹具行 | 1–30 · 可空 |
| `due` | 班次内交样分钟，仅短单行 | 2–120 · 可空 |

运行参数 `preference_quantile` 默认 0.52，范围 0.2–0.8。较高偏好倾向保留更多分族。

数据不足或输入口径不成立时，任务返回 `failed` 及诊断信息。演示使用固定种子；可用数据版本 SHA-256、运行参数与依赖版本复现。

## 批次留验选参与模型版本

同批纸的试条轮廓过近，把试条打散做随机验证会高估分族准度。选参因此按纸批做**逐批留验**：每个候选偏好分位（默认 0.20–0.80、步长 0.02）轮流留出一整批纸批，该批全部记录不参加当次拟合，留出样本按标准化平方距离锚到训练折的族代表。

- **实测配对**通过 `POST /api/family/pairs` 登记（或随选参单内联提交）：`kind=card_page` 为卡页对（已知不可同族的安全负配对），普通配对用 `expected_same` 给出实测关系；新实测重复登记按最新值照收。
- **选参规则**：任一候选在任一留验折把卡页对判成同族，该参数立即淘汰；其余候选按正确认出实测配对数最多中选，平分取更小偏好分位（与网格传入顺序无关）。报告含每个候选的逐对判定、折训练范围与计分。
- **纸批口径**：CSV 可在 11 个固定列后追加可选扩展列 `batch_id`（纸批编号）；`POST /api/family/batches/{batch_id}/seal` 封存的纸批不参与拟合与选参。
- **重试与计分**：选参单创建时冻结起算时已齐纸批、封存状态与配对快照；`POST /api/family/selection-jobs/{id}/retry` 沿用该快照重试，不读取此后新到的纸批。计分台账以（选参单、参数、配对）唯一键覆盖，重试不重复计分。
- **换版**：选参成功自动生成候选模型版本（含全量已齐未封存纸批拟合出的真实试条代表）。`POST /api/family/model-versions/{id}/promote` 用同一留验口径复验：卡页对零误并才把旧生效版退役、候选置为 active；复验不过则候选标记 rejected 并保留旧版，接口返回 `promoted:false` 与原因。
- **排队锁版**：`POST /api/runs` 省略 `parameter` 时在排队瞬间锁定当前 active 版本（也可用 `model_version_id` 显式锁定任意已登记版本，含已退役版本）；执行时按该版代表锚定分族（代表不在本数据中则按锁定参数实时消息传递），结果 `model_version` 记录版本、参数与锚定方式。班次接单与既有复核、导出流程不变。

业务规则的纯逻辑在 `backend/src/business/selection.py`（门面 `family_selection.py`、`batch_validation.py`，换版判定 `versioning.py`），持久化与接口在 `src/models/family.py`、`src/services/{family_batches,selection_jobs,model_versions}.py`、`src/routes/family.py`。`backend/tests/` 下的回归测试可用 `python -m pytest tests -q` 运行（SQLite 临时库，无需 Postgres/Redis）。

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19532/healthz
```

API `http://127.0.0.1:19532`，OpenAPI 入口 `/docs`，数据库端口 `18032`（loopback）。
网关、FastAPI、计算 worker、PostgreSQL 16、Redis 均由 Compose 管理。SQLAlchemy 负责持久化，scikit-learn/NumPy 与 SciPy 用于计算。

默认演示账号的邮箱为 `analyst@demo.local`、`reviewer@demo.local` 和 `viewer@demo.local`，统一密码 `Yangfan-demo-2026`。

| 角色 | 权限 |
|---|---|
| 分析员 `analyst` | 导入 CSV、提交计算、读取结果与导出 |
| 复核员 `reviewer` | 检查业务结果、签发或退回复核 |
| 观察员 `viewer` | 读取数据、计算、交接与审计 |

```bash
curl -fsS http://127.0.0.1:19532/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"Yangfan-demo-2026"}'
```

携带返回的 `token`，以 `Authorization: Bearer <token>` 访问业务接口。

## 演示班次

种子数据 `尺屿纸艺_crease-press-board_2026-11-29.csv` 的文件可从数据版本接口导出。

1. 导入 尺屿纸艺_crease-press-board_2026-11-29.csv，核对历史试条、夹具余次与短单交样时限。
2. 运行消息传递计划，检查连续走台免换模和预留压次。
3. 回看逾时、压次不足与独立试压的未排单项，签发本班工票。

## 维护

- 在容器内重播 seed，执行 `docker compose exec -T backend python -m scripts.seed_demo`。同内容只登记一次。
- 本地开发可安装 `backend/requirements.txt`，进入 `backend/` 后为 API 与 worker 设置相同的数据库和 Redis 连接，再分别运行 `uvicorn src.main:app` 和 `python -m src.worker`。
- `backend/src/business` 存放数据生成、核心算法和业务交接，`models/routes/services` 管理存储、认证、任务和复核，`scripts/seed_demo.py` 与 `migrations` 负责初始化。
- `BACKEND_PORT`、`DB_PORT` 控制本机端口，`SEED_DEMO` 控制启动演示数据，`DB_PASSWORD` 和 `JWT_SECRET` 配置连接与签名。部署时使用独立签名密钥及数据库密码，并关闭演示数据。
- `Role`、`Stage`、`Decision` 位于 `src/constants/workflow.py`，用于 JWT、运行响应和复核接口。
- 停止本项目用 `docker compose down`，保留数据库与计算产物命名卷。

本项目采用 MIT 许可，详见 LICENSE。
