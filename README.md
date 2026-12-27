# 投研工作台 V2

按需求/技术文档实现的首版可运行系统：FastAPI + Pydantic v2 + LangGraph 五节点业务图 + SQLite + Next.js 工作台。
事实、情景、缺口与审查分开记录；每个数字可回原文或可复算；版本化保存，旧版本永久可读。

## 1. 目录结构

```
史上最强投研智能体/
├─ backend/
│  ├─ app/
│  │  ├─ main.py / api.py          # uvicorn 入口与全部 HTTP 接口（含 SSE）
│  │  ├─ config.py                 # 环境变量配置（启动时读取项目根 .env）
│  │  ├─ domain/                   # schemas、finance（Decimal 计算）、admission（准入）、review（审查）、metrics、quote_check
│  │  ├─ quant.py                  # 量化端口契约（QuantRequest/QuantResult/Provenance），默认 DisabledQuant
│  │  ├─ store.py                  # SQLite：业务表 + datasets/records/record_cache/fetch_log + 运行辅助表；支持级联删除档案
│  │  ├─ data_layer.py             # DataRecord 标准记录、DataService、TTL 缓存与抓取留痕
│  │  ├─ use_cases.py              # 三入口校验、任务目录、Brief 构建
│  │  ├─ skills/                   # 方法卡（含 price_transmission 行业调价专用卡）
│  │  ├─ research.py               # 工具箱（预算/超时/缓存）、DemoResearcher、DeepSeekResearcher、create_researcher
│  │  ├─ pipeline.py               # 五节点：scope → collect → investigate → evaluate → commit（含综合判断与量化时机评估）
│  │  ├─ graph.py                  # StateGraph、条件路由、SQLite 检查点（data/checkpoints.db）、execute_run
│  │  ├─ investment_view.py        # 综合分析基准：原研报已核验事实 + 同期沪深300量化状态 → investment-view.v1
│  │  ├─ regime.py / market_direction.py / market_snapshot.py / market_batch.py  # 大盘量化回放、10 日方向参考模型、快照批处理
│  │  ├─ render.py                 # 引用/数值映射、块渲染、版本差异、Word 生成与回读校验
│  │  ├─ skill24.py                # Skill 2.4 核心接入：快照 → registry.yaml / sources.yaml，正式交付真实门禁
│  │  ├─ skill_charts.py           # 图表生成：调用 skill charts.py，从快照数据生成并嵌入 Word（B26/B27）
│  │  ├─ skill_model.py            # 三表模型：五表联动工作簿 + 缓存值注入 + skill verify 复核（B28）
│  │  ├─ portfolio.py / risk.py / position.py / disclosures.py  # 第四阶段：收益矩阵、尾部与归因、单股参考上限、披露穿透与方案比较
│  │  ├─ tracking.py               # 近期追踪（skills4.0 工作流集成）：基准→config、六通道采集、时间线、LLM 补判断、R01—R10 门禁、自动监控
│  │  ├─ task_retry.py             # 失败任务补跑（POST …/versions/{vid}/retry）
│  │  └─ adapters/                 # 材料解析、LLM、东财三表/研报、巨潮公告题录与 PDF 正文（cninfo）、腾讯行情、博查检索、DEMO 夹具
│  ├─ tests/                       # 177 个后端测试（领域、数据层、研究员工厂、Skill 2.4、样本 A/B、T01–T14、大盘量化、综合分析、仓位、近期追踪）
│  ├─ requirements.txt / requirements.lock
│  └─ pytest.ini
├─ skills2.4/skills2.0/            # 用户提供的 Skill 2.4（yanbao-writer v2.4）：SKILL.md、references、scripts（正式导出与图表/三表模型依赖）
├─ skills2.5/                      # 基本面写作升级版（ch0–ch5、三表/溯源/版式手册）；已把 ch0 的 .new.md 更新稿合并回正式文件
├─ skills3.0/                      # 持续覆盖方法（T0 全局约束、T1 财报点评、T3 目标价归因、T7 东财接口手册、T8 模板）；T0/T1/T7/T8 的 .new.md 更新稿已合并为正式文件
├─ skills4.0/                      # 近期追踪工作流：SKILL.md、R0 规范、R1 简报模板、scripts/recent_track.py（仅修补 AkShare 新版日线接口名）、config/样例 data/output（运行时产物不入库）
├─ web/                            # Next.js 15 App Router 工作台（采用用户改写的 web2.0 界面）
│  ├─ app/                         # 首页、基本面分析 /new/coverage、综合分析 /analysis、近期追踪 /new/refresh、
│  │  │                            # 量化分析 /quant、仓位方案 /portfolio、运行进度 /runs/[runId]、
│  │  │                            # 研究档案 /cases/[caseId]、纯享阅读 /cases/[caseId]/read
│  │  │                            # 另有 /workspace（=研报产出）、/about、/privacy、/profile、/settings、/contact/*
│  │  ├─ globals.css / studio.css / sidebar.css / portfolio.css / about.css
│  │  │  ├─ quant/quant.css / analysis/analysis.css / cases/[caseId]/read/reader.css   # 量化、综合分析与阅读模式样式
│  │  ├─ components/nav.js         # 顶栏导航、悬停面板、深浅主题切换（localStorage 持久化 + 防闪烁脚本）
│  │  ├─ components/sidebar.js     # 可折叠图标侧栏（分析导航 / 用户 / 设置）
│  │  ├─ components/progress.js    # 研报产出五步向导条（rail + 大标题）
│  │  ├─ components/ui.js          # 状态标签、区块卡、图表、证据抽屉、计算抽屉
│  │  ├─ components/RetryTasks.js  # 失败任务补跑入口
│  │  ├─ components/Portfolio*.js / AccountPortfolio.js / PlanCompare.js / PortfolioHistogram.js  # 单股、账户、图表、穿透与方案比较
│  │  └─ lib/api.js + portfolioMath.js + portfolioDraft.js + direction.mjs  # API/SSE、BigInt 组合引擎、仓位草稿、方向模型展示
├─ fixtures/demo_materials.json    # DEMO 虚构材料（甲公司 DEMO01、乙公司 DEMO02）
├─ fixtures/fund_disclosures.json  # 演示基金披露（模拟）：两个报告期、研究日后修订版、行业映射（非真实披露）
├─ .env.example
└─ README.md
```

## 2. 环境准备（先建虚拟环境）

要求：Python 3.11+、Node.js 18+（若要使用 ShortcutXL AI 建模路径，需要 Node.js ≥ 22.12 与桌面版 Excel）。

```bash
# 后端：创建并激活虚拟环境，再安装依赖
cd backend
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Windows Git Bash:   source ./.venv/Scripts/activate
# macOS/Linux:        source .venv/bin/activate
./.venv/Scripts/python.exe -m pip install -r requirements.txt   # 不激活时也可直接用 venv 内解释器
```

已锁定的版本清单见 `backend/requirements.lock`（由当前 `.venv` 导出）。依赖含 `akshare`（真实三表/公告题录 + 沪深300 行情与日历）、`pandas`/`numpy`/`scikit-learn`/`scipy`（大盘量化引擎）、`matplotlib`（图表生成）、`openpyxl`（三表模型工作簿）、`PyYAML`（registry/sources 台账）。引擎交付包声明 `pandas<3`，本机 3.1.2 实测自检与重算逐字节一致，故不锁上限。

```bash
# 前端
cd web
npm install

# 可选：ShortcutXL CLI（AI 建模路径，需 Node.js >= 22.12）
npm install -g shortcutxl
shortcut login        # 需用户在本机浏览器完成 Shortcut 账号登录后才能 shortcut_model.py run
# 探测：cd skills2.4/skills2.0 && <venv python> scripts/shortcut_model.py check
```

## 3. 配置

复制根目录 `.env.example` 为 `.env`（已在 `.gitignore` 中），按需修改：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `LLM_PROVIDER` | `deepseek` | `deepseek` 且存在密钥时真实公司使用模型；`none` 关闭真实模型（显示服务限制）；DEMO 演示公司始终走离线演示研究员 |
| `DEEPSEEK_API_KEY` | 空 | 填入你自己的 DeepSeek 密钥；只在服务端读取，不会返回给前端 |
| `DEEPSEEK_MODEL` | `deepseek-v4-pro` | 模型名（实测可用：`deepseek-flash`、`deepseek-v4-pro`） |
| `MODEL_CONFIG_ID` | `deepseek-v4-pro` | 写入真实公司快照，便于追溯模型配置（DEMO 快照固定为 `offline-demo`） |
| `DATA_DIR` | 项目根 `data/` | SQLite、检查点、上传材料与导出物所在目录 |
| `DATA_CACHE_TTL_HOURS` | `12` | 财务三表与公告题录的 SQLite 缓存时长；同一 run 内相同工具参数直接复用结果 |
| `BOCHA_API_KEY` | 空 | 博查网页检索密钥（只读线索，不作为事实证据引用）；未配置时研究员只用已准入材料；`/api/health` 的 `search` 字段反映状态 |
| `BOCHA_ENDPOINT` | `https://api.bochaai.com/v1/web-search` | 博查检索接口地址 |
| `MARKET_SNAPSHOT_PATH` | `data/market/market_v3.csv` | 大盘量化（沪深300）运行时快照（批处理产物）；缺失时回落到冻结基线 |
| `MARKET_BASELINE_SNAPSHOT` | `backend/vendor/market_regime/snapshot/market_v3.csv` | 随交付包 vendor 的冻结基线快照 |
| `MARKET_CACHE_DIR` | `data/market` | 沪深300 行情与交易日历缓存目录 |
| `MARKET_AUTO_UPDATE` / `MARKET_UPDATE_HOUR` / `MARKET_UPDATE_MINUTE` | `1` / `18` / `5` | 后端进程内每日自动更新大盘快照（周末跳过），状态见 `/api/health` 的 `market_update`；应用关闭时不会更新，可改挂系统计划任务执行 `python -m app.market_batch` |
| `TRACKING_AUTO_MINUTES` | `30` | 近期追踪自动监控间隔：后端每隔 N 分钟对已建档真实 A 股跑一轮 skills4.0 六通道采集（`0` 关闭）；状态见 `/api/health` 的 `tracking` |
| `BUDGET_*` | standard 12/16、deep 24/32 | 模型调用与检索调用上限 |
| `MAX_CONCURRENCY` | `3` | 巨潮 PDF 下载并发数（1 至 5），研究后台线程池固定 2 个工作线程 |

前端如需修改后端地址，在 `web/.env.local` 写 `NEXT_PUBLIC_API_BASE=http://127.0.0.1:8000`。

### 大盘量化（沪深300 历史回放 + 收盘后引擎）

交付包 v3.0.0 原样 vendor，算法与因子口径未改动：

- `backend/vendor/market_regime/` — 只读回放模块 + 冻结基线快照 `snapshot/market_v3.csv`（2016-01-04 → 2026-12-22）
- `backend/vendor/market_engine/` — 收盘后批处理引擎（HMM 按年重拟合、逻辑回归按月重训）+ 交付夹具
- `backend/app/regime.py` — 适配层：进程内单次加载、时间口径统一、诊断限制透出、快照热重载
- `backend/app/market_direction.py` — 10 日方向参考模型（比较 T+11 与 T+1 收盘价），只输出 `direction_10d`（概率、历史基准、`reference_only=true`），不用于推断个股涨跌
- `backend/app/adapters/csi300.py` — 沪深300 行情与交易日历（akshare 主源 + 腾讯补位与交叉校验）
- `backend/app/market_snapshot.py` / `market_batch.py` — 批处理与命令行入口
- 后端 lifespan 内每日 18:05（`MARKET_AUTO_UPDATE` 可关闭）自动更新运行时快照，并写入 `/api/health` 的 `market_update`（`auto/at/last_run/last_ok/last_day/last_error`）；`/quant` 页面与 `/api/market/regime/history` 提供历史序列绘图

```bash
# 1) 收盘后更新快照（北京时间 18 点后单实例执行；缺省取最近已收盘交易日）
cd backend && ./.venv/Scripts/python.exe -m app.market_batch
./.venv/Scripts/python.exe -m app.market_batch --day 2026-12-23

# 2) 只读查询；as_of 必填，接受日期或带时区时间
curl "http://127.0.0.1:8000/api/market/regime?as_of=2026-12-23"
```

**数据源分工（互补，不互相污染）**

| 来源 | 覆盖 | 角色 |
| --- | --- | --- |
| akshare `index_zh_daily_sina` | 沪深300 2002-01-04 起，含 high/low/close | 历史全量主源 |
| 腾讯指数日线 | 仅回溯到 2005-04-08 | 近期补位 + 交叉校验，不能独立满足 2005-01-04 预热 |

akshare 失败时用「本地行情缓存 + 腾讯补齐缺失交易日」继续生成；两者在重叠日收盘价相对偏差超过 1bp 时**直接抛冲突拒绝出快照**，不静默择一。批处理失败一律保留上一版快照（引擎原子替换 + 拒绝回滚）。

**快照两层**：运行时快照 `data/market/market_v3.csv`（批处理产物）优先，缺失时回落到随包冻结基线；`snapshot.snapshot_source` 标明 `runtime` / `baseline`，文件变化自动热重载，无需重启服务。

返回要点：`status`（`ok` / `stale` / `no_data`）、`requested_as_of` 与 `actual_as_of`（非交易日会回退，调用方必须展示实际可用日）、`fallback_used`、`current_interpretation_allowed`、`trend` / `trend_days`、`risk_20d` / `risk_days`、`return20`、`volatility_20d_ann`、`hmm`、`high_volatility_5d`、`direction_10d`、`display_notice`、`snapshot`。

约束：18 点前只用前一日及更早（18 点为运行约定，不代表数据源已发布）；`stale` 与 `no_data` 不得继续当期解读；`validation_status=diagnostic_only`，波动概率包含上涨与下跌，**不得展示为跌幅、下跌概率或个股结论**，也不进入证据准入链路。交付包未提供定时任务，需自行挂系统调度并加超时、告警与重试。

## 4. 启动

```bash
# 终端 1：后端（在 backend 目录；虚拟环境已建好）
./.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 终端 2：前端（在 web 目录）
npm run dev        # 开发模式 http://localhost:3000
# 或生产构建：npm run build && npm run start
```

打开 <http://localhost:3000>。DEMO 演示公司（甲公司 / 乙公司）始终使用确定性离线演示研究员，不调用模型、结果可复现；真实公司在 `.env` 配置 `DEEPSEEK_API_KEY` 后使用 DeepSeek 模型（`deepseek-v4-pro`）；未配置密钥时真实公司会明确显示服务限制，不会伪装产出。

### 样本快速体验

- **样本 B（甲公司）**：验证一个观点 → 点击“填入样本 B（甲公司）”→ 开始研究。V1（+5%）得 250 万元、达标 230 万；在“更新上次判断”里把价格变化改为 2%，得到 V2：220 万元、距目标差 10 万元；再排除基期来源，得到 V3：220 万元被撤销。
- **样本 A（乙公司）**：验证一个观点 → 点击“填入样本 A（乙公司）”→ 开始研究。行业调价函不能推出乙公司利润增长；未给假设时收入与利润结论均为缺口。

## 5. 测试

```bash
cd backend
./.venv/Scripts/python.exe -m pytest tests/ -q
```

当前结果：`177 passed`。测试全部走真实 Store、真实五节点图与 FastAPI 应用（临时目录数据库），不依赖外部网络（大盘量化批处理测试用交付包自带夹具离线跑通）。

```bash
cd web
npm test           # 13 项前端测试（11 项组合精确计算 + 2 项方向模型 reference_only）
npm run build      # Next.js 生产构建
```

| 测试文件 | 覆盖内容 |
| --- | --- |
| `tests/test_domain.py` | 金融纯函数（样本 B 达标/不达标/临界值、样本 A 敏感度）、Decimal 与展示舍入、准入规则 T02–T05、量化契约、审查规则 |
| `tests/test_data_layer.py` | 标准化记录、TTL 与重叠参数缓存、同 run 工具去重、失败留痕、可读稳定证据 ID、披露时间缺失/截止日/DEMO 准入门禁 |
| `tests/test_regime.py` | 大盘量化回放契约：交割样例数值、18 点边界、非交易日回退、stale/no_data、非法入参、快照缺失回落基线、诊断限制字段、API 200/422/503 |
| `tests/test_market_snapshot.py` | akshare 主源采用与缓存、腾讯补位、来源冲突拒绝、补位不得绕过 2005 预热、日历补位、18 点规则、目标日校验、批处理产物对齐交付夹具（逐字节）、失败保留旧快照、运行时优先与热重载 |
| `tests/test_research.py` | 研究员工厂：结构化输出修复一次、连续失败存诊断并转缺口、预算耗尽有限退出、无密钥服务限制、DEMO 始终离线研究员、模型草稿归一化（额外键、自造缺口类别、假设数组/说明文字、带单位数值丢弃） |
| `tests/test_skill24.py` | Skill 2.4 台账适配（证据 → sources.yaml、变量/计算/假设 → registry.yaml）、真实运行 validate_report.py（B01 等真实阻断、B26/B27/B28 已清零）、正式导出 409 写回 `audit_status` 与 `audit_details` |
| `tests/test_charts_model.py` | 图表生成并嵌入 docx（6 图、图题 1..6 连续、资料来源行）；三表模型五表联动、公式与缓存值、勾稽复核 verified；样本 A 缺利润表输入时不伪造模型（B28 如实阻断） |
| `tests/test_acceptance.py` | 样本 B V1/V2/V3、样本 A、T01、T06–T14、材料上传/证据抽屉/只读追问/列表接口 |
| `tests/test_portfolio.py` | 第四阶段 V0.1：精确离散尾部权重、窗口数/未来隔离/缺口对齐、参考上限与 `/api/portfolio/simulate` 错误码 |
| `tests/test_portfolio_v2.py` | 第四阶段 V0.2/V0.3：规格 5.3 尾部与归因断言、共同收益矩阵、多标的缺价剔除与缺口统计、ETF 代码、`/api/portfolio/returns` 契约与错误码 |
| `tests/test_disclosures.py` | 第四阶段 V0.4/V0.5 后端：披露截止日筛选与修订、公开日缺失/非法记录、一层穿透金额恒等式与行业未知、多基金逐只贡献、方案去重与超现金拒绝、`/api/portfolio/disclosures` 契约与错误码 |
| `tests/test_investment_view.py` | 综合分析与大盘方向：`direction_10d` 截止日回退与 `reference_only`、原研报上下文冻结（`investment-view.v1`）、公司/截止日不匹配 422、定稿含「综合判断」与「量化与时机评估」且大盘进入时机评估 |
| `tests/test_case_delete.py` | 档案删除：`DELETE /api/cases/{id}` 级联清理版本/运行/证据/来源/事件，404，运行中 409 |
| `tests/test_market_auto.py` | 每日自动更新大盘快照：定时开关、写入运行时快照、记录 `market_update` 状态 |
| `tests/test_quote_check.py` | 真实财务/公告等数据源的报价与字段一致性校验 |
| `tests/test_websearch.py` | 博查检索适配：未配置密钥降级、只读线索不作为事实证据、错误处理 |
| `tests/test_task_retry.py` | 失败任务补跑：`POST /api/cases/{id}/versions/{vid}/retry` 契约与状态恢复 |
| `tests/test_tracking.py` | 近期追踪（skills4.0 集成）：代码/市场映射、从基准快照生成 config 与 base 三件、DEMO 拒绝、时间线窗口过滤与倒序、逻辑复核归一化、总览输出、无密钥明确报错、真实风险章节提取（去角标/去缺口）、同版本 config 缓存复用与版本变化重建、并发写 JSON 原子性 |
| `web/tests/portfolioMath.test.mjs` | 11 项前端测试：真实 A 股/ETF/DEMO 代码、金额校验、有理数舍入、参考上限、三档方案、直接与基金穿透合并、未知披露、CE 与预算内排序 |
| `web/tests/direction.test.mjs` | 方向模型展示：只在同一实际截止日展示、`reference_only` 约束、缺失时不伪造方向 |

### 验收项对照

| 编号 | 验证点 | 位置 |
| --- | --- | --- |
| 样本 B | +5% → 250 万达标 230 万；+2% → 220 万差 10 万；临界售价 10.3 元/件、临界涨幅 3%；V1/V2/V3；排除基期来源后撤销 220 万且导出不含 220 | `test_sample_b_v1_v2_v3`、`test_sample_b_calculations` |
| 样本 A | 行业调价函不得推出本公司利润增长；有假设时电子布收入 11、公司收入 101、+1%，利润未知 | `test_sample_a_industry_notice_cannot_jump_to_profit`、`test_sample_a_revenue_sensitivity` |
| T01 | 入图前校验 422、零模型调用 | `test_t01_validation_rejects_before_graph` |
| T02–T05 | 时点版本、来源独立性/转载/线索、口径匹配、论断与原文一致 | `test_t02_*` … `test_t05_*` |
| T06 | 只收集、单章（风险）、单章缺前置 | `test_t06_collect_only_single_chapter_and_missing_chapter` |
| T07 | 最多一次补证、工具超时、错误与缺口分离 | `test_t07_bounded_repair_and_tool_timeout` |
| T08 | 幂等键、过期父版本 409、事件续看、重启恢复 | `test_t08_idempotency_conflict_events_and_recovery` |
| T09 | 量化端口 disabled / 超时 / 样本不足 / 真实零值 / 修订号不匹配 | `test_t09_quant_port_states`、`test_quant_*` |
| T10 | 更正公告使旧结论失效 | `test_t10_correction_material_invalidates_old_conclusion` |
| T11 | 单段改写、导出旧版本、正式交付 409 门禁 | `test_t11_rewrite_export_old_version_and_formal_gate` |
| T12 | 无密钥服务限制、DEMO/真实命名空间隔离、材料内提示注入不生效 | `test_t12_service_limit_namespace_and_prompt_injection` |
| T13 | 正文/卡片/图表/Word 共用同一变量与计算版本、同一舍入 | `test_t13_same_number_across_card_chart_docx` |
| T14 | deep 只改覆盖与篇幅，不放宽引用、不改变历史数值 | `test_t14_depth_changes_coverage_not_numbers` |

## 6. 架构要点

- **业务图**：`scope → collect → investigate → evaluate → commit`。`collect_only` 在 collect 后直接进入 commit；`evaluate` 仅在存在缺口、未尝试过补证且 `repair_count == 0` 时回 collect 一次（有界补证）。LangGraph 检查点使用独立 `data/checkpoints.db`，`thread_id = run_id`。
- **运行方式**：`POST /api/runs` 入图前完成全部校验，返回 `202`；后台线程池执行图，进度写入 `events` 表，`GET /api/runs/{id}/events` 以 SSE 推送，支持 `Last-Event-ID` 续看，终态发送 `done`。服务重启时未完成运行会被标记失败，不产生半成品版本。
- **准入**：身份与命名空间（DEMO 材料不能用于真实公司）、当时可知与修订版本选择、线索类不直接作证、可定位（页码/段落/表/单元格/时间戳）、独立性（同 origin 转载只计一源）、口径（单位换算、累计/单季、实绩/预测分列、数值冲突拒绝）。
- **真实数据层**：`DataService` 通过 akshare 获取东方财富按报告期三表（利润表/资产负债表/现金流量表）与巨潮公告题录，统一转换为 `DataRecord` 后写入 `datasets/records/record_cache/fetch_log`；记录本体与查询参数成员关系分表，重叠报告期/公告区间不会互相覆盖缓存。缓存键为数据类型、证券代码与参数，默认 12 小时，同一 run 内相同参数不重复取数或消耗预算。真实公司无上传材料时，collect 也会先自动预取三表和公告，再由模型按任务取证；接口异常与空数据只登记错误或缺口，不编造数值。
- **巨潮公告正文**：在截止日向前 460 天的目录里选取最新年报、半年报、一季报和三季报，以及近 90 天的其他公告，优先下载定期报告。每次最多处理 40 份，每份最多 40 MB。PDF 与按内容指纹索引的分页文本缓存于业务库同级的 cninfo 目录。解析失败保留题录，具体错误可查 fetch_log 中的 announcement_pdf 记录。上传 PDF 仍限 10 MB。两条路径都逐页分块，每段最多 700 字符，扫描件不做 OCR。
- **检索额度**：三类固定预取与 PDF 下载各自限量，研究员外部检索按剩余任务数分配，未用额度留给后续任务。本地全文检索、预取复用和 SQLite 有效缓存不占额度。同一轮博查按规范化查询和返回条数去重。网页摘要仅作为线索。
- **时间与定位口径**：三表保留东财字段、报告期、披露日期、原始元单位与来源 URL；每份公告独立保存标题、日期和原文链接，成功提取的 PDF 另存文件指纹、页码与原文偏移。只有披露日期时按当日 23:59:59（Asia/Shanghai）作为可知时点并显式记录假设；披露日期缺失时不得用抓取时间伪装披露时间，该记录不通过“当时可知”准入。数据源证据使用可读稳定 ID（公司代码、报告期、报表/公告标识），自动生成的变量与准入证据同步进入研究工具和最终快照。
- **计算**：`domain/finance.py` 全部用 `Decimal`，阈值判断用未舍入值，展示层才舍入；每个计算记录输入、版本与缺失原因。用户假设只进入情景计算，不改写事实变量。
- **渲染**：模板占位符白名单（`{v:key}`、`{pctv:key}`、`{wanv:key}`、`{c:calc_id}`、`{pctc:calc_id}`、`{wanc:calc_id}`、`{wana:key}`、`{pcta:key}`、`{e:evidence_id}`），未解析占位符或未准入证据阻断成稿与导出；同一映射同时驱动卡片、报告、图表与 Word。
- **版本与快照**：快照保存完整块、证据、计算、审查、缺口、变更说明与规则/Skill 版本；`refresh` 只重做受影响部分并复用父版本其余内容，父版本非当前版本返回 409。差异由 `render.diff_snapshots` 计算（用户调整、新增/移除证据、计算差异、文本差异）。
- **导出与 Skill 2.4 门禁**：工作底稿 `.docx` 由快照生成并回读校验（标题、版本、正文、数字、引用角标、图表、页脚标识），校验不通过拒绝导出。正式交付不再硬编码阻断：`app/skill24.py` 把快照映射为 `registry.yaml`（管数：证据变量、用户假设、计算，保留公式/情景/来源）与 `sources.yaml`（管证：每条准入证据的类型、等级、日期、定位、原文、引用段落），随后调用用户提供的 Skill 2.4 `scripts/validate_report.py` 对生成的 docx 执行 B1–B28 校验。校验器输出是唯一门禁来源：BLOCKER 按规则编号归并写入 409 的 `reasons`，完整结果写回快照 `audit_status` 与 `audit_details`，台账、门禁报告、图表、三表模型与待检 docx 落盘 `data/exports/<case>/<version>-gate/`；仅当 BLOCKER 清零时才返回正式交付文件。
- **图表生成（B26/B27）**：`app/skill_charts.py` 调用 Skill 2.4 `scripts/charts.py`，只从快照的已准入变量、用户假设与复算结果出图，不引入新数字。有销量/售价/单位变动成本/固定成本时生成 6 张图：成本与利润结构环形图（公司质地）、利润驱动瀑布图（投资逻辑）、基期与情景利润对比柱状图、售价×单位变动成本敏感性热力图、利润随售价变动迷你图（财务）、不同售价情景与目标对比柱状图（结论）；仅有公司收入与分部收入时生成 5 张图（收入结构环形、增速拉动柱状、收入敏感性热力、收入趋势迷你、收入对比柱状）。图按章节归位，图题含图型关键词并配「资料来源」行；缺基础变量时跳过对应图，不伪造。
- **三表模型（B28）**：`app/skill_model.py` 从销量、售价、单位变动成本、固定成本与 `price_change` 假设构建 Assumptions / PL / BS / CF / Checks 五表联动工作簿（预测单元格全部为公式，Python 复算值写入 xlsx 缓存值，Excel 打开会全量重算），再调用 `scripts/shortcut_model.py verify` 复核三条勾稽、公式占比与双向计息；通过后把 `model` 块写入 `registry.yaml`（`tool=manual`，B28 记 WARN 要求人工复核）。期初资产/负债/权益与税率、分红率、利率为显式假设并在 Checks 页留痕；缺利润表基础变量时不生成模型，B28 如实阻断。
- **只读追问**：只在当前版本已准入证据上检索并附来源，不修改版本。
- **量化端口**：`QuantPort` 协议 + `DisabledQuant` 默认实现；结果契约校验 `request_id / hypothesis_id / input_revision`，非 `ok` 必须带原因且结果为空，`ok` 必须带 provenance、非空结果与显式 estimate。
- **综合分析（`/analysis`，verify + 原研报基准）**：
  - 只能针对已有档案发起，公司、截止时刻必须与原研报一致（不同则 422）；提交时后端用 `investment_view.compose()` 从原研报冻结 `investment-view.v1`（已验证事实摘录、原判断立场、同期沪深300量化状态、下次核验事件与边界声明），写入该次运行的 `run_scratch`。
  - 任务集为 `T-FACTS / T-THESIS / T-COUNTER / T-SCENARIO / T-RISK`；给模型的提示附原研报线索与同期市场背景，并强制：公司事实必须重新定位本次准入证据、禁止沿用旧证据编号；大盘只用于提出风险核查问题与说明短期波动环境，不得作为公司证据、不得用指数概率推断个股方向或改变盈利假设。
  - 定稿由 `pipeline._apply_reference_verify_context()` 合成：`BLK-ANSWER` 改为「综合判断」，分 ① 基本面复核（准入证据数、核验通过论断数、缺口数/影响结论数、审查阻断、3 条关键已核验事实带引用）② 市场与量化环境（沪深300 趋势、20 日年化波动、波动档位、未来 5 日高波动概率、10 日上涨概率对比历史基准）③ 时机评估（规则合成：基本面完整度 × 市场波动档位 + 下次核验事件 → 是否具备出手条件与仓位节奏，明确「只判断波动环境，不证明或推翻公司披露、不预测个股涨跌」）；`BLK-MARKET-CONTEXT`（note，标题「量化与时机评估」）保留冻结的 `investment_view` 供追溯。
  - 页面上的「原研报观点摘录 · 研报时点（脚本生成）」由 `compose()` 模板摘录，不是模型生成的新观点；默认问题文本也会把原研报结论摘录带入观点框，可自行改写。
  - **分析类型联动（基本面分析 / 追踪近况）**：`/analysis` 与 `/new/coverage` 不再用「深度/简洁」区分，改为选择「分析类型」。选「追踪近况」不会走 verify/coverage 流水线，而是真正进入近期追踪模块（skills4.0）：`/analysis` 按当前所选档案跳到 `/new/refresh?case_id=…&autostart=1` 并自动触发生成近期简报；`/new/coverage` 隐藏章节与「下一步」，列出已有基准档案，点击后同样带 `autostart=1` 跳转并自动生成简报。`/new/refresh` 消费 `autostart=1` 后会从地址栏移除该参数，避免刷新重复生成。
- **纯享阅读模式与档案管理**：`/cases/[caseId]/read` 全屏单节渲染（顶栏返回、进度条、章节 chips、上一节/下一节），一次只渲染当前一节；首页对尚无版本的档案不再显示「阅读」，改为运行状态 +「查看运行进度」；`DELETE /api/cases/{case_id}` 在事务内清理该档案的 run_scratch/usage_log/checkpoints/快照/运行/证据/来源/事件（运行中 409，不存在 404）；案例页头部提供「算仓位」按钮，把股票代码、名称、截止日与版本带入 `/portfolio`。
- **近期追踪（skills2.5 / skills3.0 / skills4.0 工作流集成）**：
  - **入口**：`/new/refresh?case_id=…`（侧栏「近期追踪」、首页入口、案例页头部「近期追踪」按钮），左栏选择已有档案（仅当前版本），先把基准研报的结论/投资逻辑/风险作为锚点。
  - **基准与配置**：`backend/app/tracking.py` 从基准快照生成 `skills4.0` 配置与 base 三件（`data/tracking/<case>/config.yaml`、`base/registry.yaml`、`base/sources.yaml`、`base/<名称>_<版本>_基准研报.md`；DEMO 不支持）。投资逻辑从 `T-THESIS` 已核验论断抽 1—3 条（短名称如「逻辑1·收入」）；风险取自风险项或风险章节块（去掉「缺口：」与 `[E#]` 角标后取前 4 条）；观察项取自下次核验；行业关键词从基准正文自动抽取产品词，可用 `data/tracking/_overrides/<TICKER>.yaml` 覆盖评级、目标价、同业、板块、行业/政策关键词、观察清单与逻辑。配置与 base 文件按「版本 + 截止日 + 覆盖文件 mtime」缓存并原子写入，页面轮询不会反复重写 2MB+ 的 `sources.yaml`。skills4.0 文档与脚本逻辑不改，仅修补 AkShare 新版日线接口名（见第 11 节）。
  - **采集与留存**：后台调用 `skills4.0/scripts/recent_track.py fetch --days 14`，六通道（公司公告、业绩预告、日线派生盘中异动、行业全站搜索、大盘、政策）写入 `skills4.0/data/<ticker>/news.jsonl`（append-only，按 `pub_time` 升序，含 tier/primary/url/pub_time/quote/fetched_at）与 `snapshot.json`；按 `id` 去重。窗口固定为查询日向前 14 个自然日（简报用约 10 个交易日，覆盖周五盘后与周末政策）。
  - **自动监控与并发安全**：打开追踪页时若该标的超过 10 分钟未抓取会自动后台补抓并轮询刷新；后端 lifespan 每 `TRACKING_AUTO_MINUTES`（默认 30 分钟）对所有已建档真实 A 股跑一轮采集，`/api/health` 的 `tracking` 暴露状态；界面每 30 秒静默刷新时间线，未读新资讯自动出现。同一标的的采集/同步抓取按标的加锁串行；状态与简报 JSON 用唯一临时文件 + 重试 `os.replace` 原子写入，多标签页轮询与定时监控并发时不再因 Windows 文件占用报 500 或写坏配置。
  - **近期简报**：`POST /api/tracking/{case_id}/briefs` 后台三步：① 脚本 `brief --days 10` 生成事实与来源骨架（事件/投资要点▌/基本数据/盈利预测/相关研究/信息来源，事实段与 [S#] 已填好）；② DeepSeek 把骨架里 `〔待判〕` 补成有倾向的判断——提示词加载 skills4.0 R0/R1 全文与 skills3.0 T0 的接口契约/单季口径摘录，硬性要求保留信息来源与 [S#]、正文 850—1400 字、每段 ≤240 字、逻辑复核逐条给强化/中性/证伪、归因落三态；③ 脚本 `validate` 跑 R01—R10，若可修复门禁（R02/R03/R04/R07/R08/R09/R10）未过自动修一轮；R05/R06 等数据类门禁未过保留为草稿并在界面点名原因。结果（markdown、门禁逐条、模型配置）落盘 `data/tracking/<case>/briefs/<TB-…>.json`，支持历史切换与 Markdown 下载。
  - 模型输出若把逻辑名称与「强化/中性/证伪」写得相隔太远，`_normalize_logic_verdicts()` 只做格式归一（在名称后紧贴补上 `=原判定`，找不到名称时在「基本数据」前补一行默认中性），不改变判断语义。
- **仓位与账户风险模拟（第四阶段 V0.1 → V0.2 → V0.3）**：
  - **V0.1（保留）**：`risk.py` + `position.py` + `POST /api/portfolio/simulate` 保留单股参考上限与 ES95/VaR95 旧接口，旧测试继续通过；行情来自 `adapters/market.py`（腾讯财经公开前复权日线，支持 A 股与场内 ETF；DEMO 使用本地夹具 `fixtures/demo_market_dates.json` + 确定性合成价格，生产环境 `APP_ENV=production` 拒绝 DEMO）。
  - **共同收益矩阵**：`POST /api/portfolio/returns` 按上海交易日历取最近 1,260 个已收盘交易日，先建日历再放价格，行与行对应同一对起止日期；任一证券在窗口中缺价时只剔除受影响的整行，逐证券记录 `missing_by_symbol` 与 `dropped_count`，共同窗口不足 500 返回 422 `INSUFFICIENT_HISTORY` 并附实际行数、最低要求与缺口统计。
  - **V0.2 单股损益分布**：`web/lib/portfolioMath.js` 用 BigInt 定点数与有理数精确复算：期末盈亏直方图（20 组等宽、全相等一组、次数合计必须为 N）、赚钱/持平/亏钱次数与亏损均值、最差范围选择（展示最差 30%/20%/10%/5%，详情列出 ES70/ES80/ES90/ES95，独立强调卡片位于情景测算下方）。参考上限固定按 ES95 计算，不受展示范围影响；ES≤0 时禁用参考上限并解释；投入为零显示「尚未模拟投入」；界面标注模拟数据与口径说明。原「亏到什么程度你会在意」亏损线卡及直方图参考线已移除（简化交互）。
  - **V0.3 账户对比**：把现有持仓（A 股/场内 ETF，填「持有多少股」，按 `/api/portfolio/returns` 返回的 `last_close` —— 有效截止日最近的前复权收盘价 —— 折算市值并四舍五入到元；历史日期使用前复权价，与当日实际市价可能有偏差；名称自动带出，重复代码合并）与买入前可用现金放进同一批历史窗口。结果卡片上下堆叠：先「账户里有什么」，再「买入前后，你最关心的三个数」，每项写明口径（亏损线 = 账户总资产 × 所选比例或自定义金额；最差 5% 时段平均亏损；历史样本最大一次亏损）。买入金额滑块本地重算、拖到 0 两列完全一致、现金同步减少；下方按账户最差 5% 时段的精确尾部权重分解各持仓贡献（CES），赚钱的持仓显示「平均抵消损失」，可展开最差时段起止日期、各资产盈亏与账户合计复算，并校验权重合计、贡献合计与未舍入分解，附「这些数是怎么算出来的？」分点说明。单股亏损预算留在单股页，不参与组合判断。
  - **输入持久化与页面体验**：单股/账户模式的输入、持仓、期限、亏损线与子标签保存在 sessionStorage（`finagent-portfolio-draft`），切页或刷新后恢复；单股结果第 4 张为独立强调的「你想看最差的多少段行情？」卡片（不再保留旧「亏到什么程度你会在意」亏损线与分布图参考线）；方案比较改为白话口径，计算逻辑不变；持仓重叠在演示披露数据下明确提示真实基金披露尚未接入、真实 ETF 按「未识别」处理；案例页「算仓位」按钮可把标的与截止日带入。
  - 前端均采用模式下输入变化本地重算、代码集合/截止日/持有期变化重新取数，请求序号防止旧响应覆盖新结果；滑块与选择项调整不发网络请求。
  - **V0.4 持仓重叠（基金一层穿透）**：组合页子标签「持仓重叠」独立于历史行情请求。`POST /api/portfolio/disclosures` 只返回研究截止时刻已公开的披露：报告期结束日与公开可用时间都不得晚于截止时间；只有公开日期没有时分时按下一交易日 09:30 开盘后可用处理并标注 `next_trading_day_open`；同报告期取截止时已公开的最新修订；公开日缺失不使用，严禁回填。基金按净资产权重、非负有限、识别股票合计 ≤1 校验；只展开一层，非股票/衍生品/现金等进入未识别且不分摊。前端用有理数精确计算：同一套方案 `S = unique{0, floor(x/2), x}`；`I_j = Σ f_i A_ij`，`E_j = d_j + I_j`，`U = Σ f_i (1 - Σ_j A_ij)`，并校验两条金额恒等式。展示三方案下的股票直接/间接/合计与占账户比例、行业已识别比例（含个股行业或行业未知）、基金未识别、账户现金；点击间接金额弹出多基金逐只贡献（基金名称、市值、权重、报告期、公开日期、来源）；无披露显示「间接持仓未知」而不是 0，基金不可用时金额全记未识别，历史 ES 与方案比较继续工作；区分「基金可识别比例（无基金时显示不适用）」与「已确认股票占账户」；未识别余额明确提示「已识别 X 元，另有 Y 元未穿透」。
  - **V0.5 方案比较（不买 / 买一半 / 买全部）**：复用同一共同收益矩阵与精确尾部权重。`L^(s) = -Ra^(s)`、`V_k = W - L_k`、`z_k = V_k / W`；CRRA 效用（γ=1 为对数，γ≠1 为幂效用）先逐行算效用再等权平均并反解为确定性等价财富 CE（仅浮点用于对数/幂，其余精确）；只在所有期末财富为正且有限时计算，否则该方案 CE 不适用但保留历史风险；校验最小财富 ≤ CE ≤ 平均财富、相同行 CE 等于该金额、CE1 ≥ CE3 ≥ CE6（允许 0.01 元误差）。账户损失预算可留空或填 0 到 W 的整元（空与 0 不同）；可行性按 `ES95 ≤ B`，严格按 S5 顺序：预算为空或未选 γ 仅并排展示；无可行方案提示不买方案也超标的差额；仅一个可行方案标「唯一满足预算的金额」；可行方案缺 CE 提示比较不完整；否则标记预算内 CE 最高者，与最高值相差不足 0.01 元并列。界面只用「本次比较中预算内等价财富最高」，不标「最佳仓位」；预算余量、差值均用未舍入原值计算后再按分展示；改金额/γ/预算/展示尾部只在本机重算，不发网络请求。
  - **web2.0 接入（当前界面）**：独立 `/portfolio` 页面与侧栏「仓位方案」，案例页头部「算仓位」按钮自动带入公司、代码、截止日与版本；单股、已有持仓、方案比较和持仓穿透复用上述精确引擎。所有新增样式使用当前设计变量，深浅主题一致。当前验收：13 项前端测试、167 项后端测试、生产构建通过；浏览器实测单股 100,000 元现金 / 3,000 元亏损预算、账户 600143 持有 1,000 股按 ¥12.09 折算 ¥12,090、方案比较与穿透、刷新后草稿恢复、案例页「算仓位」带入均正常，控制台无错误。
  - **V0.4/V0.5 验收记录**：后端 `tests/test_disclosures.py` 9 项与当时全量 `78 passed`（当前全量 167 passed）；Node 精确引擎对照规格第 8 节样例（ES95 10,800/12,200/13,600，平均期末财富 100,810/101,265/101,720，CE 三档与差值 389.02 元，预算 0/10,000/12,200/13,000 的状态与优选）及 CE 边界用例通过；浏览器 E2E `verify_v45.mjs` 65/65 通过，覆盖 E01–E04、U01–U04（含同步打乱窗口顺序、展示尾部切换无网络）与 R01；原 V0.2/V0.3 回归 `verify_v2.mjs` 60/60 通过。R01 真实试算使用真实 ETF 510300（60,000 元）+ 股票 600176（买入 20,000 元），共同窗口 1,240 段、腾讯前复权行情；真实披露源尚未接入，界面如实把 510300 的 60,000 元列为基金未识别并展示演示说明，不伪造真实披露。证据与截图见 `.screenshots/v45-r01-evidence.json`、`.screenshots/v45-fixture-overlap.png`、`v45-fixture-plans.png`、`v45-real-overlap.png`、`v45-real-plans.png`。

### 主要 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 服务与模型配置状态、检索（`search`）、大盘自动更新（`market_update`）、DEMO 公司与材料、Skill 2.4 门禁可用性 |
| GET | `/api/skills` | 方法卡元数据 |
| POST/GET | `/api/materials` | 上传并解析材料 / 列表 |
| POST | `/api/runs` | 创建 verify/coverage/refresh 运行（202，支持 `Idempotency-Key`；verify 可带 `reference_report` 冻结原研报基准，公司/截止时刻不匹配 422） |
| GET | `/api/runs`、`/api/runs/{id}` | 运行列表与详情（状态、阶段、用量、错误） |
| GET | `/api/runs/{id}/events` | SSE 事件流（`Last-Event-ID` 续看） |
| GET | `/api/cases`、`/api/cases/{id}` | 档案列表与详情（版本列表、当前版本） |
| DELETE | `/api/cases/{case_id}` | 删除档案并级联清理版本/运行/证据/来源/事件/检查点（运行中 409、不存在 404） |
| GET | `/api/cases/{id}/versions/{vid}` | 版本渲染视图（块、卡片、章节、引用、数字、审查、缺口、量化等） |
| GET | `/api/cases/{id}/versions/{vid}/investment-view` | 综合分析基准 `investment-view.v1`：原研报已核验事实、立场、同期沪深300量化状态（含 `direction_10d`）、下次核验与边界 |
| POST | `/api/cases/{id}/versions/{vid}/retry` | 失败任务补跑（202） |
| GET | `/api/cases/{id}/versions/{vid}/diff?against=` | 两版本差异 |
| GET | `/api/evidence/{eid}?case_id=` | 证据原文与定位 |
| POST | `/api/cases/{id}/versions/{vid}/export` | 导出（`delivery=worksheet` 返回 docx；`formal` 真实运行 Skill 2.4 门禁，未通过返回 409、`reasons`、`gate` 与 `warnings`） |
| POST | `/api/cases/{id}/versions/{vid}/questions` | 只读追问 |
| POST | `/api/portfolio/simulate` | V0.1 保留：单股参考上限（历史 ES95/VaR95；失败返回 `{code, message}`：422 `INVALID_INPUT` / `INSUFFICIENT_HISTORY` / `INVALID_RISK`、503 `DATA_UNAVAILABLE`） |
| POST | `/api/portfolio/returns` | V0.2/V0.3 共同收益矩阵：入参 `symbols`、`as_of`、`horizon_days`；返回 `symbols`、`rows`（`start`/`end`/`returns` 十进制字符串）、`source`、`adjustment`、`effective_as_of`、`dropped_count`、`missing_by_symbol`、`names`、`last_close`（有效截止日最近的前复权收盘价，用于把持股数折算成市值）；样本不足 422 附 `rows_available`/`min_required`/缺口统计 |
| POST | `/api/portfolio/disclosures` | V0.4 截止日可用披露：入参 `etf_codes`、`as_of`；返回截止时刻、`source`、`notice`、`industry_effective_date`、`industry_map` 与按基金代码归组的 `funds`（`status`、`fund_name`、`report_end`、`published_at`、`available_at`、`availability_assumption`、`weight_basis`、`identified_weight`、`items`、`reason`）；按截止日筛掉未公开/研究日后修订版本，只展开一层；披露文件缺失或违规返回 503 `DATA_UNAVAILABLE` 等错误码 |
| GET | `/api/market/regime` | 大盘量化回放（`as_of` 必填）；返回趋势/波动档位/20 日年化波动/未来 5 日高波动概率/`direction_10d`/快照来源等 |
| GET | `/api/market/regime/history` | 指定截止日与窗口的历史序列，供 `/quant` 页面绘图与悬停查看 |
| GET | `/api/tracking/{case_id}/overview` | 近期追踪总览：近 14 自然日资讯时间线（一级/线索/六通道/等级统计）、行情快照、基准逻辑、采集与简报状态、最新简报；默认对过期资讯自动后台补抓 |
| POST | `/api/tracking/{case_id}/collect` | 触发一次 skills4.0 六通道采集（后台线程；`force` 是否忽略新鲜度；`sync=true` 可同步返回结果） |
| POST | `/api/tracking/{case_id}/briefs` | 生成近期简报（后台线程：骨架 → 模型补判断 → R01—R10 门禁，可自动修复一轮；`sync=true` 可同步） |
| GET | `/api/tracking/{case_id}/briefs`、`/api/tracking/{case_id}/briefs/{brief_id}` | 简报历史索引与单篇详情（markdown、门禁逐条、是否草稿） |

## 7. 已知缺口与限制

1. **DeepSeek 真实调用已用 `deepseek-flash` 联调，但覆盖面有限**：实测真实公司 verify（上传 CSV 材料）端到端通过，5 次模型调用产出与样本 B 一致的 250 万元 / 230 万元 / 20 万元 / 临界售价 10.3 元/件 / 临界涨幅 3% 及图表、风险、缺口与引用；真实公司 coverage 已在 CASE-001（600143 金发科技）跑通 V1/V2，真实公司 reference verify（综合分析）已在 CASE-002 跑通 V1。但真实模型输出偏冗长（单次 verify 约 30–46 条论断、20 余条缺口），复杂任务可能耗尽检索预算，且 refresh / 追问的真实模型路径尚未逐一实测。真实模型草稿经过程序归一化（额外键、枚举别名、假设值格式）与论断程序核验，未通过核验的论断会标记并触发 R-QUOTE-001，不会进入正文。无密钥环境仍可用假代理跑契约测试。
2. **真实数据源的覆盖仍有限**：研报已自动接入东财三表、巨潮公告题录与 PDF 正文、东财卖方研报题录、博查网页检索（只读线索，不得作为事实证据）；真实公司可在不上传材料时取证；但东财三表属于聚合数据，未能解析的巨潮公告仅保留题录。卖方研报仅取题录/评级/盈利预测，未解析 PDF 全文；宏观、行情估值和行业数据仍需补充（研报中涉及的行业口径常因此缺口）。接口不可用时显式降级为缺口；`quant_requested=true` 在默认 `DisabledQuant` 下返回 `disabled` 及原因。第四阶段模拟仍仅接入腾讯财经公开前复权日线用于历史窗口收益，不与研报三表混用。
2.1 **基金真实公开披露源尚未接入（V0.4 缺口）**：当前 `backend/app/disclosures.py` 读取本地演示披露 `fixtures/fund_disclosures.json`（报告期 2026-06-30 / 2026-09-30、2026-12-20 修订版、演示行业映射），并在响应与界面明确标注「演示披露（模拟）」。因此真实 ETF（如 510300）在 R01 试算中 `status=unknown`，其市值按「基金未识别」处理、间接持仓显示「间接持仓未知」，行业映射对真实股票 600176 也未知。真实公开披露源与真实行业映射尚未验收，接入前不得把演示权重当真实基金持仓；V0.4 的计算、截止日筛选、穿透恒等式与失败降级均已用演示数据和规格样例验证。
3. **正式交付：图表与三表模型已解决，仍被正式报告要件阻断**：正式导出真实运行 `validate_report.py`（B1–B28）。当前 CASE-005 V1 实测 **BLOCKER 12 项 / WARN 8 项**：B26/B27（图表数量、图型与章节分布）、B14（表题）、B28（三表模型留痕）已清零，B28 转为 WARN（`tool=manual`，须交付说明写明原因并双人复核；`prompt_ref` 未填）。剩余 BLOCKER 均为“工作底稿不是正式报告”造成：B01/B25（正文用 `[E#]` 而非 `[S#]` 溯源角标）、B11（缺核心观点/风险提示/目录等 6 项）、B12/B13（缺盈利预测点值表与可比公司估值对比表）、B16（缺口文本含“（待”占位）、B17（3 个正文段超过 250 字）。下一步需按 ch0–ch5 生成正式报告 docx、把引用改为 `[S#]` 溯源（书签/超链接）并补估值表。样本 A 缺销量/售价/成本等利润表输入，不生成三表模型，B28 对其如实阻断。
4. **ShortcutXL 已安装但服务暂不可登录**：已通过 winget 升级 Node.js 到 26.15.1（ShortcutXL 要求 ≥22.12）并全局安装 `shortcutxl@0.5.4`，`shortcut_model.py check` 四项（node / shortcut / openpyxl / Excel）均通过。但 Shortcut 官方 2026-12-14 安全事件公告说明服务自 12-04 下线后正在分阶段恢复（先企业客户，尚未给出所有套餐的恢复时间）；实测 `shortcut login` 返回 `Failed to initiate device code: 403`、`api.shortcut.ai` 返回 403，当前无法登录或使用云端 `run`。工作台不代持账号凭据，自动流水线使用 `tool=manual` 的可复核建模路径；待 Shortcut 恢复且用户在本机执行 `shortcut login` 后，可用 `shortcut_model.py plan/run/verify` 走 AI 建模并替换 registry.model。
5. **三表模型期初项目为建模假设**：证据未披露期初货币资金、有息负债、股本、未分配利润、固定资产，工作簿将其作为显式假设（150/100/50/150/150 万元）并在 Checks 页列明；所得税率、分红率、营运资金变动、资本开支按 0 假设，利息按期初余额计息以避免循环引用。模型仅用于满足三表联动与公式纪律，不构成投资结论，须人工复核。
6. **PDF 仅文本层解析**：扫描件/图片型 PDF 无 OCR，上传会因无法提取文本被拒绝或证据不可定位。
7. **材料披露时间取上传时间**：保守满足“当时可知”，无法补录历史披露时点；上传早于研究截止时刻的材料才能被准入（DEMO 材料在 fixture 中带固定披露时间）。
8. **DEMO 模式始终为确定性离线演示研究员**：不调用模型（即使配置了密钥），用于验证业务规则、计算与版本流转；快照固定标注 `offline-demo`，不能代表真实模型的研究质量。
9. **并发与恢复**：后台执行为进程内线程池（默认 2 个工作线程），多实例部署需外置任务队列；服务重启后未完成运行标记为失败并保留事件，需用户重新发起（幂等键可避免重复提交）。
10. **只读追问为轻量检索式回答**：按已准入证据做中文切分匹配并附引用，不调用模型做长文推理。
11. **综合分析的定位与边界**：`verify` 带 `reference_report` 时强制与研报同公司、同截止时刻，本质是「同截止日复核」；判断“判断变没变”请用近期追踪（refresh，可更新截止日/新增材料）。综合判断与时机评估由 `pipeline._apply_reference_verify_context()` 基于本次复核统计与冻结的沪深300状态按规则合成，不是模型自由撰写；指数状态只影响波动环境与节奏判断，不改写公司事实、不预测个股涨跌、不构成买卖建议；该规则尚未经回测验证有效性。页面「原研报观点摘录 · 研报时点（脚本生成）」为模板摘录，不是新生成的观点。
12. **个股量化研究仍缺位**：`quant.py` 仅提供 `QuantPort` 契约与 `DisabledQuant`；架构里「03 评估投资时机」的个股量化一半尚未实现（目前可用的量化只有沪深300大盘回放/方向参考与 `/api/portfolio/*` 单股、账户历史模拟）。
13. **近期追踪的数据源与门禁边界**：采集只走东财公开接口（公告、业绩预告、日线、全站搜索、财经栏目、7×24 快讯），未接交易所逐笔实时行情——「盘中异动」由日线派生（最新交易日日线/本地缓存兜底），不是实时逐笔监控；接口限流或改版时脚本回退本地缓存并记录 `fetch_error`，缺失通道不编造。R06 要求 6 个通道里至少 4 类有记录，安静期个股可能只有行业 + 政策 2 类，门禁会保留 FAIL 作为草稿并在正文声明缺失通道；这不是内容错误，界面会点名原因。简报判断依赖 DeepSeek（无密钥时只能看时间线）。
14. **近期追踪的行业关键词为启发式**：默认从基准正文命中常见产品词并加公司名/代码，可能召回泛行业新闻（多为 L4 线索，不进正文结论）；可在 `data/tracking/_overrides/<TICKER>.yaml` 写 `industry/boards/peers/industry_keywords/policy_keywords/rating/target_price/watchlist/logic` 精调。基准没有评级/目标价/年度预测点值时简报会如实写「基准未提供」，不编数字。

## 8. 真实模型联调记录（deepseek-flash）

- 配置：项目根 `.env`（已在 `.gitignore`）设置 `LLM_PROVIDER=deepseek`、`DEEPSEEK_MODEL=deepseek-flash`、`MODEL_CONFIG_ID=deepseek-flash`；密钥只从服务端读取，`/api/health` 不返回密钥。
- 场景：真实公司（CN:600519）上传 4 行 CSV 材料（销量 100 万件、基期平均售价 10 元/件、单位变动成本 6 元/件、固定成本 200 万元），verify 提问“成交价较基期上涨 5% 能否达到 230 万元”。
- 结果：运行成功，`model_config_id=deepseek-flash`，5 次模型调用 / 16 次检索调用；结构化输出 5 个任务全部一次通过；生成 250 万元、230 万元、20 万元、临界售价 10.3 元/件、临界涨幅 3% 的计算与图表；答案、风险、缺口、审查与引用完整，工作底稿检查通过。
- 联调中发现并修复的问题：
  1. 研究员工厂对真实模型返回类而非实例，`node_investigate` 未实例化导致 `missing 1 required positional argument: 'toolbox'` → 在调用前按本次运行的工具箱与预算实例化。
  2. 模型草稿与严格 schema 的格式偏差（自造 `gaps.kind`、`assumed_values` 写成数组或带说明文字、额外字段、带单位数值）导致全部任务 `structured_output_failed` → 系统提示明确字段、枚举与规范变量键；解析层增加草稿归一化（不补造必填字段，缺失仍触发一次修复）；带单位的数值直接丢弃，不猜测换算。
  3. 模型在论断文本中夹带证据 ID，导致原文数字核验误判 → 系统提示要求论断只写自然语言；数字核验前剔除记录 ID 元数据。
- 同时确认：配置密钥后 DEMO 演示公司仍走离线演示研究员（0 次模型调用、`offline-demo`、样本 B 输出 250 万元不变）。
- 空材料真实数据复验（CASE-013 V1，CN:600176 中国巨石）：verify 运行成功，5 次模型调用；版本视图形成 154 条可回溯引用与 128 个财务变量，未出现“引用证据不存在/未准入”的 ID 诊断。结论与支持块给出 2026 年前三季度营业总收入 180.78 亿元、归母净利润 53.46 亿元、经营现金流 39.57 亿元，并明确经营现金流约覆盖归母净利润 0.74 倍、净利润 0.72 倍（本期未覆盖）。研究状态仍为 `partial`：公告正文、行业/分部数据缺失，且部分模型推算比例未通过逐字原文核验，均保留为审查或缺口，不伪装成完整正式研报。
- 重叠缓存实测：真实财务 4 期与 8 期、公告 90 天与 120 天分别首次取数后，再次查询均命中 `record_cache`；provider 各仅调用 2 次，重复结果的记录数与 ID 集合一致。旧版本缓存没有独立成员关系，升级后的首次访问会重建，避免信任已被覆盖的旧 `params_key`。

## 9. Skill 2.4 接入记录（门禁 + 台账 + 图表 + 三表模型）

- 来源：用户提供的 `skills2.4/skills2.0/`（yanbao-writer v2.4，`SKILL.md`、`references/ch0–ch5`、`scripts/validate_report.py` 等）；工作台只调用其校验器与模板契约，不修改 skill 源文件。
- 依赖安装（2026-12-21）：后端 venv 新增 `numpy==2.4.6`、`matplotlib==3.11.2`、`openpyxl==3.1.5`、`PyYAML==6.0.5`（已写入 `requirements.txt` 与 `requirements.lock`）；系统经 winget 将 Node.js 升级到 `v26.15.1` 并全局安装 `shortcutxl@0.5.4`；`shortcut_model.py check` 显示 node / shortcut / openpyxl / Excel 四项通过。
- 台账适配（`backend/app/skill24.py`）：
  - `sources.yaml`：按角标顺序把已准入证据映射为 `S1..Sn`（与正文 `[E1]..[En]` 一一对应），字段含类型（一手公告/用户上传材料/演示材料（虚构）等）、标题、日期、等级、定位（页码/表/单元格/字段/记录）、原文、引用段落；上传材料与虚构演示材料不冒充一手公告（L4）。
  - `registry.yaml`：`meta`（ticker、名称、报告类型、数据截止日、版本）+ `vars`（证据变量按原始单位与来源 `S#`、用户假设单列为 `ASSUMPTION`、计算结果标 `EST` 并保留公式与情景标记）+ `model`（基础变量齐备时由 `skill_model.py` 构建并经 `shortcut_model.py verify` 复核后写入；缺输入时不伪造，由 B28 如实阻断）。
- 图表生成（`backend/app/skill_charts.py`）：调用 `charts.py` 的 `donut / bar / waterfall / sparkline` 与同风格本地热力图渲染，从快照数据生成 6 张图（仅收入/分部收入时为 5 张），嵌入工作底稿附录并按「一、公司质地 / 二、投资逻辑与驱动链 / 三、财务与情景测算 / 五、核心结论」章节归位；图题含图型关键词、图后紧跟「资料来源」行；`to_docx` 回读校验图片数、图号连续性与资料来源行。
- 三表模型（`backend/app/skill_model.py`）：五表联动工作簿（Assumptions / PL / BS / CF / Checks），预测单元格全部为公式，Python 复算值注入 xlsx 缓存值；`shortcut_model.py verify` 复核结果 `status=verified`、`f9={bs_balance: true, cash_to_bs: true, equity_roll: true}`、公式占比 PL 1.0 / BS 1.0 / CF 0.67、双向计息通过；样本 B 情景下简化经营利润 250 万元与报告计算一致，三条勾稽差额均为 0。
- 门禁执行：正式导出先生成待检 docx，再以子进程运行 `validate_report.py <docx> --registry … --sources … --json gate_report.json --min-figs 5|6`；BLOCKER 按规则编号归并为 `reasons`，完整结果写回快照 `audit_status` / `audit_details`；台账、门禁报告、图表、三表模型与待检 docx 落盘 `data/exports/<case>/<version>-gate/`。
- 真实公司 CASE-005 V1 实测（接入图表与模型后）：BLOCKER 12 项 / WARN 8 项，`audit_status=blocked`；B26/B27（图表数量、图型、章节分布）、B14（表题）、B28（三表模型留痕）已清零，B28 转为 WARN（`tool=manual` 须人工复核、`prompt_ref` 未填）。剩余阻断为 B01/B25（工作底稿用 `[E#]` 而非 `[S#]` 溯源）、B11（缺核心观点/风险提示/目录等 6 项）、B12/B13（缺盈利预测点值表与可比公司估值表）、B16（缺口文本含占位词）、B17（3 个正文段超 250 字）。
- 尚未接入：ch0–ch5 正式报告文档生成与 `[S#]` 溯源渲染（书签/超链接）、盈利预测点值表与可比公司估值表；ShortcutXL CLI 的 `run` 路径需要用户执行 `shortcut login` 登录账号后使用（当前自动流水线为 `tool=manual`）。

## 10. 近期追踪接入记录（skills2.5 / 3.0 / 4.0）

- 来源：用户提供的 `skills打包.zip` 解压到 `skills2.5/`、`skills3.0/`、`skills4.0/`（原始文件保留；`.new.md` 更新稿已合并回正式文件，见第 11 节）。工作台调用 `skills4.0/scripts/recent_track.py` 的 `fetch / brief / validate`，新增配置生成、线程编排、DeepSeek 补判断与结果留存；脚本逻辑不改，仅修补 AkShare 新版日线接口名。
- 真实端到端实测（2026-12-25，CASE-001 金发科技 600143 / 基准 V2，2026-12-24 截止）：
  - 采集：`fetch --days 14`（2026-12-11 → 2026-12-25），新增 48 条并落盘 `skills4.0/data/600143.SH/news.jsonl`——政策 36（L2 15 / L4 21）、行业 12（L4 线索）；本期公告、业绩预告、盘中异动、大盘 0 条（安静期，脚本行情接口限流时回退本地缓存），并生成 `snapshot.json`（2026-12-24 收 12.09 元、+2.54%、市值 322.34 亿）。
  - 简报：窗口 2026-12-11—2026-12-24（10 交易日），骨架准入事件 5 条（政策 L2）；DeepSeek 补判断耗时约 1 分钟，门禁 R01—R10 实测 **9 PASS / 1 FAIL**——仅 R06 通道覆盖（2/6，安静期，正文已声明缺失通道），可修复门禁 R07 逻辑复核经模板约束与格式归一后通过（L1 收入=中性、L2 现金流=中性、L3 毛利率=中性），正文 1133 字、超长段 0、〔待判〕 0。产物留存 `data/tracking/CASE-001/briefs/`。
  - 页面浏览器实测：`/new/refresh?case_id=CASE-001` 左栏档案、48 条时间线（时间戳/通道/等级/原文链接）、频道统计、门禁徽章、简报渲染（事件 / 投资要点▌ / 基本数据 / 盈利预测与估值 / 相关研究 / 信息来源）均正常，控制台无报错。
  - 自动监控：`/api/health` 的 `tracking` 暴露 `auto/interval_minutes/last_run/fetched/errors`；打开页面超过 10 分钟未抓取会后台补抓并轮询刷新。

## 11. 新标的全链路实测（中国核电 601985）与修复记录

用全新标的「中国核电（CN:601985）」把基本面分析 → 综合分析 → 近期追踪 → 风险仓位四条链路完整跑通，暴露的问题均已修复并复测：

### 11.1 实测结果（2026-12-25，deepseek-flash，截止 2026-12-24 15:00）

- **基本面分析（coverage → CASE-003 V1，五章全选 / deep）**：RUN-004 正常结束；采集阶段巨潮公告 30 份并取得 30 份 PDF 正文，准入 1,559 条证据（独立来源 51 个）；研究员 6/6 任务完成，论断 176 条（核验通过 129、拒绝 47）、假设 25 条、缺口 43 条、反证检索 25 次；定稿五章正文与深度附录齐全（公司与业务 814 字、投资逻辑 5,422 字、财务与估值 918 字、风险与反证 1,460 字、结论与核验计划 752 字），`research_status=partial`（无三表模型输入，符合预期），工作底稿检查 `passed`。
- **综合分析（verify → CASE-004 V1，参考 CASE-003 V1）**：RUN-005 正常结束；5/5 任务，论断 123 条（核验通过 100）、缺口 32 条（27 项影响结论）、反证检索 23 次；定稿 `BLK-ANSWER` 为「综合判断」，含 ① 基本面复核 ② 市场与量化环境 ③ 时机评估（沪深300 震荡、20 日波动档位中、10 日方向仅作参考），并保留「量化与时机评估」块。
- **近期追踪（CASE-003 · 601985.SH）**：`collect --days 14` 新增 69 条（行业产业 16、大盘 17、政策 36；公告/预告/盘中异动 0 条，安静期且无三级异动），行情快照补全为 2026-12-24 收盘 9.50 元 / +0.21% / 市值 1,953.96 亿；`brief --days 10` 首版门禁 **9 PASS / 1 FAIL**（仅 R06 3/6 通道有记录，缺失通道已在正文声明，按数据类失败保留草稿），逻辑复核三条均为中性；`/analysis → 追踪近况 → 前往生成追踪简报` 与 `/new/coverage → 追踪近况` 两条入口在浏览器中均确认会跳转 `/new/refresh?case_id=CASE-003` 并自动生成新简报（TB-20261225-032704）。
- **风险与仓位（601985）**：`/api/portfolio/simulate`、`/api/portfolio/returns`（601985 + 600143 + 000001 共同窗口 1,240 段、`last_close` 9.50 元）、`/api/portfolio/disclosures` 均返回正常；浏览器实测 `/portfolio?symbol=601985` 单股试算（10 万现金 / 3,000 预算 → 参考上限 26,336 元、ES95 11.39%）、加入持仓 510300 1,000 股后的账户对比与持仓重叠（演示披露提示、未识别说明）正常；方案比较在无持仓与有持仓下均成功渲染 `plan-table`，另用实际 601985+510300 收益矩阵在精确引擎复算计划金额 30,000 元的三档方案，确定性等价财富分别为 104,004.23 / 104,152.07 / 104,291.66 元（γ=1），列间有差异。
- **页面与导出**：CASE-003 / CASE-004 档案页与阅读模式、`/new/refresh?case_id=CASE-003` 时间线与简报门禁明细、`/new/coverage` 追踪近况列表均无控制台错误；工作底稿导出成功（约 6.6 秒、1.1 MB）；正式导出按预期 409 阻断并给出真实 B01/B17/B11 等原因（工作底稿仍非正式报告）。

### 11.2 本次发现并修复的问题

1. **新标的近期简报无法生成（`BRIEF_SKELETON_FAILED`）**：`skills4.0/scripts/recent_track.py` 的 AkShare 降级分支仍调用旧接口名 `stock_zh_a_daily` / `stock_zh_index_daily`，而当前环境 AkShare 1.20.94 已更名为 `stock_zh_a_hist_sina`（及 `stock_zh_a_hist_tx`）/ `index_zh_daily_*`，东财 `push2his` 限流时三级兜底全部失败，脚本报「三路取数均失败，无法确定交易日窗口」。已改为依次尝试腾讯/新浪新接口并回退旧接口名（数值清洗 NaN），新标的无需预先缓存也可取到日线、补全交易日窗口与快照日期。
2. **基准风险退化为占位文本**：真实 coverage 研报没有 `risks` 列表，风险内容位于 `kind=chapter` 的「风险与反证」块，`extract_risks` 只认 `kind=risk` 导致 `base.risks` 恒为「详见基准报告风险章节」。已支持识别风险章节块，截取「缺口：」之前的已核验风险线索、去除 `[E#]` 角标后生成 R1—R4。
3. **并发写状态文件偶发 500**：多标签页轮询 `/api/tracking/{case}/overview?auto=1` 与后端定时监控同时工作时，`_write_json` 使用固定 `.tmp` 名在 Windows 上触发 `PermissionError: 拒绝访问`，导致 overview 500；同时 `build_config` 每次轮询都重写 2.6MB `sources.yaml`，多标签页时 CPU 被占满，`/api/health` 延迟 3 秒以上、Word 导出超过 4 分钟超时。已改为：唯一临时文件 + 重试 `os.replace` 的原子写（JSON/YAML/报告均适用）、`fetch_ticker` 按标的加锁串行、`build_config` 按版本缓存；修复后 overview 约 0.3 秒、导出恢复 6.6 秒，并补充并发写与缓存单元测试。
4. **冗余 skill 文件清理**：把 5 份 `.new.md` 更新稿合并回正式文件名并删除重复文件（`skills2.5/ch0-全局约束与口径管理`、`skills3.0/T0、T1、T7、T8`），同步更新 `tracking.py` 的 T0 读取路径；`.gitignore` 改为忽略整个 `skills4.0/data/` 与所有 `*_近期简报_*.md` 运行时产物。

### 11.3 仍存在、本次未改的限制

- 安静期个股公告/预告/盘中异动通道为空，R06（6 通道至少 4 类有记录）会 FAIL，按数据类门禁保留为草稿并在正文声明缺失通道；这是门禁设计而非内容错误。
- 东财 `push2his` 日线接口在本机常被限流，脚本依赖本地缓存 / AkShare 腾讯、新浪源兜底；腾讯行情接口在连续大量请求后偶发 10 秒以上延迟（前端 `api()` 未设超时，等待较久但最终成功）。
- 正式导出仍被 Skill 2.4 门禁阻断（B01 无 `[S#]` 来源角标、B17 长段、B11 缺核心观点/免责/页眉等），尚未生成正式报告版式。
- 基金披露仍为演示数据（`fixtures/fund_disclosures.json`），真实 ETF 按「未识别」处理；个股量化仍为 `DisabledQuant`，仅沪深300 大盘量化与仓位历史模拟可用。
