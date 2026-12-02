# MakeMoney Wave 1 工程实施计划（双模型融合定稿）

> **适用基线**：Git Commit `d8a8005`（Python `3.12` / `akshare 1.20.70` / SQLite `3.53+` / React 18 + Tailwind CSS v4 + Vite 6）
> **战略上位文档**：[docs/STRATEGY.md](../STRATEGY.md)
> **制定说明**：本计划由两套独立架构方案（全仓 Phase 0 实证审计 + Codex `6.2sol-astra-ultra` 本机源码深审）交叉对撞、经合伙人拍板取舍后融合定稿，按 **P0 → P7 串行做扎实** 执行，可直接作为本机分阶段施工与验收的总蓝图。

---

## 0. Phase 0 实证审计基线与必避深坑（施工前必读）

以下均为针对 commit `d8a8005` 源码及本机 `.venv` 已核验的客观事实，**任何阶段施工不得违背**：

| 审计项 | 源码/环境实证定位 | 强制工程约束 |
| :--- | :--- | :--- |
| **既有测试兼容基线** | `backend/tests/test_monitor_engine.py`（13 个）、`test_platform_features.py`（19 个）、`test_team_engine.py`（30 个），共 **62 个** `unittest.TestCase` 测试方法 | 全部 62 项原有测试必须原样通过；后端历史路由、`5 角色 /api/team/roster` 及模拟盘契约封存兼容不删；另建磁盘 SQLite 多连接测试补齐内存 `StaticPool` 盲区 |
| **账户混淆风险** | `entities.py:166,294`、`tools.py:282`、`platform_routes.py:463`、`routes.py:899`：`tool_get_portfolio_status` 与 `/api/journal/ai-review` 读模拟仓，旧 reset 整表清模拟订单 | **P1 首要任务是彻底隔离模拟账与真实/手工跟踪账**，严禁拿模拟仓给实盘做风控或复盘 |
| **同步模拟执行 vs 异步实盘** | `broker.py:12,155`、`risk.py:11`、`monitor.py:91`、`jobs.py:281`：`PaperManualBroker.execute_order()` 同步返回已成交 `TradeOrder` 并内部提交事务 | 保留整条 `PaperManualBroker` 模拟链不变；实盘另建 **`OrderIntent → BrokerOrder → BrokerTrade`** 异步状态机，防止旧 `PAPER_AUTO` 策略误获实盘权限 |
| **安全与单实例漏洞** | `main.py:61` 写死 `allow_origins=["*"]`；`start.ps1:4` 硬编码路径且带 `--reload` | 必须改为仅回环监听 `127.0.0.1`、收紧 CORS Origin/Host、敏感写接口加本地会话凭据、增加 Windows 单实例锁并去掉实盘 `--reload` |
| **图片导入与 DeepSeek 冲突** | `platform_routes.py:325-370`、`test_platform_features.py:215`：旧 `import-image` 向默认纯文本 `deepseek-chat` 发送 `image_url` 且默认 `auto_save=True` | 新守护台走独立的 `preview → confirm` 接口；旧 `import-image` 保留签名与视觉客户端测试契约，但在客户端工厂层做能力校验，**禁止向纯文本 DeepSeek 发送图片** |
| **排雷数据静默误报** | `market_data.py:355` 雷达降级把旧缓存写回刷新 mtime；`market_data.py:715` 新闻失败返回 `[]`；`deepseek_engine.py:129` 据此输出“近期暂无显著异常” | 先修数据状态机（显式 6 态），绝不允许接口报错被展示为“无风险”；旧缓存展示绝不刷新新鲜度 |
| **AKShare 1.20.70 实码深坑** | 核查 `.venv` 源码确认：① 巨潮 `stock_zh_a_disclosure_report_cninfo` 默认日期停在 2023 年；② 东财解禁 `stock_restricted_release_queue_em` 已乘 `10,000` 而新浪版保留万股原值；③ 新浪 `stock_financial_abstract` 内部硬拼 `sh`；④ 资金流 `stock_fund_flow_individual_hist_em` 为日频且北向日持股接口已移除 | ① 巨潮每次显式传起止日期；② 解禁建立统一股数金样换算测试；③ 财务主源用东财 `stock_financial_analysis_indicator_em(symbol="000001.SZ", indicator="按报告期")`；④ 不调用已移除的北向日持股接口 |
| **miniQMT（`xtquant`）硬约束** | 官方 `xttrader` 文档：① `order_remark` **最多 24 个英文字符**；② `order_stock_async` 返回请求序号，回报才关联 `order_id`；③ 查询返回 `None` 兼表失败或空；④ 跨日当日查询不含昨日成交；⑤ 回调内严禁同步 SDK 查询；⑥ 无 `order_target_percent` / `passorder` | ① 用数据库唯一映射的短 ASCII token（≤ 20 字符）写入 `order_remark`，不把备注当柜台幂等；② 独立 Windows 子进程隔离 SDK/DLL/ABI；③ 证据不足进入 `UNKNOWN` 保留预占并人工/交割单核销 |
| **前端耦合与设置页雷区** | 6 个文件倒向依赖 `MonitorPage.tsx`；`TeamCards.tsx` 依赖 `DashboardPage.RadarSummary` 和 `StrategyLabPage.StrategyFocus`；`AgentTeamPage.tsx:54` / `TeamCards.tsx:244` 硬编码跳转 `screener`/`strategy-lab`；`SettingsPage.tsx:77-85` 点“测试模型”会先保存整张表单（含 QMT/风控开关）！ | 先抽离共享组件与类型，再合页；`AgentTeamPage` 唯一实例 + 稳定 key + 双层 `hidden` 保活 SSE；设置页彻底拆开**测试模型 / 保存基础设置 / 独立实盘授权**三个动作 |

---

## 1. 六大核心架构定稿

### 1.1 数据库与并发：保留 SQLite + 引入 Alembic（`render_as_batch=True`）
- **启动严格顺序**：获取 Windows 单实例锁 → 核验 DB 路径与版本 → **SQLite 在线备份**（`sqlite3.Connection.backup`，严禁运行中裸拷贝 `.db`）→ 执行 Alembic 迁移 → 完整性（`PRAGMA integrity_check`）/外键/关键行数校验 → 启动 FastAPI、调度器与独立桥。
  - 空库从基线迁移升级；无 Alembic 版本的旧 `makemoney.db` 先核对表/列/索引指纹，匹配已知结构才 `stamp` 后升级；陌生结构进入只读诊断态；失败用已验证备份回滚。
- **并发与事务纪律**：
  - 仅放本机磁盘；启动强制核验 `journal_mode=WAL`，每连接设 `foreign_keys=ON`、`busy_timeout=5000`，资金写入用 `synchronous=FULL`；
  - `qmt_bridge` 子进程**绝不直接读写 SQLite**，回调事件拷贝入 IPC 队列由主进程单一消费者落库；
  - 实盘资金写入收敛到统一短事务入口（`BEGIN IMMEDIATE` 或带 `revision` 乐观锁原子更新）；所有行情、OCR、LLM、Webhook 调用**严禁包裹在写事务内**；长 SSE 与导出遵循 `orchestrator.py:676` 在调用模型前 `rollback()` 释放读事务的做法；
  - 新资金金额/价格使用整数股数 + 明确刻度（API 用十进制字符串传输避免浮点漂移），时间戳带时区并另存上海交易日。
- **核心数据契约（新增/演进表与不变量）**：
  - **账户与持仓快照 (`guardian_accounts`, `account_holdings`)**：`account_id`, `mode` (`MANUAL_TRACK | QMT_SIM | QMT_LIVE | PAPER`), `broker_account_ref`, `source`, `revision`, `as_of`, `coverage`；持仓键 `(account_id, exchange, symbol)`，`quantity`、`sellable`、`cost`、`cash` 分开表达（未知可空）；旧 `RealHolding.broker_name` 迁移映射为独立 `MANUAL_TRACK` 账户。
  - **导入批次与行 (`holding_import_batches`, `holding_import_rows`)**：`batch_id`, `account_id`, `base_revision`, `source_kind` (`MANUAL_EDIT | CSV | EXCEL | TEXT | SCREENSHOT_OCR`), `file_hash`, `captured_at`；每行保留原值、规范值、警告/冲突及用户决议；重复确认幂等返回首次结果；账户期间变动返回 `409` 并重算 Diff。
  - **条件单与授权 (`condition_rules`)**：`rule_id`, `revision`, `account_id`, `instrument`, `kind`, `params`, `quantity_cap`, `expires_at`, `grant_hash`, `armed_by`, `armed_at`；移动止盈另存启动条件、高水位与最后有效行情时间；**改参数、换账户、过期均自动使原授权失效**。
  - **实盘意图、委托与成交 (`order_intents`, `broker_orders`, `broker_trades`)**：`intent_id`, `idempotency_key` (`UNIQUE`), `short_remark_token` (`UNIQUE`, ≤20 ASCII), `account_id`, `origin`, `grant_hash`, `state`, `broker_order_id`, `broker_trade_id`, `broker_trading_day`, `revision`；未决资金/股份预占与意图同事务；委托与逐笔成交分表；成交唯一键限定在 `(account_id, broker_trading_day, exchange, broker_trade_id)`。
  - **证据与通知发件箱 (`risk_fetch_records`, `risk_events`, `notification_outbox`)**：按 `(symbol, domain, window)` 记录抓取状态与原文链接；通知记录 `event_id`, `channel`, `delivery_state`, `attempts`，与触发事件同事务入发件箱后异步投递。

### 1.2 持仓入账策略：手工与文件主力 + 可插拔 OCR 预留（务实落地）
- **Wave 1 主力通道（0 号用户每日实测）**：
  1. **极速手工管理**：针对个人 3–15 只低频持仓，守护台直接提供**极速新增持仓、行内编辑股数/成本/止损/止盈、一键清仓归档**（30 秒内完成，100% 精准零幻觉）；
  2. **券商 CSV / Excel / 文本粘贴导入**：纯本机离线解析，自动识别“持仓快照” vs “交割流水”，兼容 UTF-8 BOM / GB18030 / `.xls` / `.xlsx`、前导零、`="600519"`、千分位、多行头部摘要与不同券商列别名；交割单按成交编号去重并登记逐笔成交与费用（不靠“同日同价同量”三字段误杀合法双成交）。
- **OCR / 截图导入（能力完整预留，不强绑外部模型服务）**：
  - 定义清晰可插拔的 `OCRAdapter` 协议与**按表头横坐标分列 + 字高/纵向重叠聚行**的结构化解析管线，并在后端路由（`POST /api/holding-imports/preview` + `/{id}/confirm`）与前端弹窗中完整保留截图粘贴/上传入口与 Diff 确认交互；
  - 若本机已安装 `rapidocr-onnxruntime`（后续随时可插装）或用户显式配置了独立视觉模型，则直接跑通截图解析；**若当前环境未配置 OCR 引擎/视觉模型，前端优雅提示“当前未启用 OCR 引擎，可直接使用手工录入或导入同花顺 CSV/Excel”**，绝不阻塞主程序启动或验收；
  - **铁律**：截图快照默认 `coverage = PARTIAL`（缺行仅表示未观察到，绝不自动批量清仓）、**绝不从截图差额反推成交流水**、QMT 绑定账户的导入/OCR 仅作核对证据不可覆盖较新的券商快照。

### 1.3 排雷数据层与单向行动卡：每个“未检出”都要有覆盖证据
- **5 大风险域主备源（基于本机 `akshare 1.20.70` 实码校验）**：
  1. **公告**：首选巨潮 `stock_zh_a_disclosure_report_cninfo`（显式传起止日期 + 分页核验），东财个股公告补充，保留公开原文链接；
  2. **股东减持**：原公告关联预披露计划/进展/完成/终止 + 东财 `stock_ggcg_em(symbol="股东减持")` 补充已披露变动（按股东+计划+事件日去重）；
  3. **限售解禁**：东财 `stock_restricted_release_queue_em` + 新浪 `stock_restricted_release_queue_sina`，**统一换算为“股”并通过同一事件金样校对 `10,000` 倍单位差**；
  4. **财务摘要**：首选东财 `stock_financial_analysis_indicator_em(symbol="000001.SZ", indicator="按报告期")`，统一报告期与公开披露日期（防未来数据泄漏）；新浪 `stock_financial_abstract` 仅作沪市受限备源；
  5. **主力资金流**：东财 `stock_fund_flow_individual_hist_em(symbol, market)`（明确标注日频与最后已知交易日，不可用时显式缺数）。
- **显式 6 态证据模型**：每次抓取均持久化 `status` ∈ `{OK, PARTIAL, STALE, RATE_LIMITED, ERROR, UNSUPPORTED}` + `as_of` + `fetched_at` + `completeness` + `evidence_refs`。**仅当状态为 `OK` 且窗口/分页/新鲜度全部通过时，界面和早报才可写“本窗口未检出”**；LLM 只能引用已入库证据 ID 或如实说明缺口。
- **调度分层与防打扰行动卡**：15 秒盘中巡检只消费报价和已入库事件；公告按持仓集合分钟级合并拉取；解禁按日、财务披露后、资金流盘后刷新；按真实上游域共享限流与退避。
- **飞书 / 企微单向行动卡**：包含脱敏账户、标的、触发事实、数据时间、持仓影响、下一步人工动作、公开原公告链接与**本机待办编号**（**不放 `localhost` 链接，不承载实盘一键确认**）；严格校验 HTTP 状态与飞书 `code == 0` / 企微 `errcode == 0`，经 `notification_outbox` 去重、限次重试与持久化终态。

### 1.4 `miniQMT` 独立子进程桥与实盘异步状态机
- **独立 Windows 子进程（`backend/qmt_bridge/`）**：
  - 拆分 `protocol.py`、`main.py`、`xt_adapter.py`、`simulator.py`；主程序通过继承管道或限定当前 Windows 用户的命名管道通信（带协议版本、账户绑定、请求 ID、会话代次与心跳），**不强制在主程序安装 `xtquant`**，同时天然划出未来对外公开审计的安全代码边界；
  - 独立仿真子进程 `simulator.py` 拥有独立券商账本，支持从“手机同花顺侧”注入外部下单/成交/撤单，以及注入回调重复/乱序/丢失、部分成交、断线、跨日、`None` 返回等故障，与 `xt_adapter.py` 共用同一套合同测试。
- **实盘订单状态机**：
  - `DRAFT → AUTHORIZED → RESERVED → DISPATCHING → ACKNOWLEDGED → PART_FILLED → FILLED`，辅以 `BLOCKED / REJECTED / CANCEL_PENDING / CANCELED / UNKNOWN`；记录剩余量并支持“部分成交后撤余量”；
  - **两阶段落库防重单**：先在本机短事务落库意图 + 预占资源 + `DISPATCHING` + 唯一短 ASCII `short_remark_token`（≤20 字符），提交后再向桥发送；主进程崩溃恢复或桥重连时先订阅缓存增量、再查券商快照对账；手机端成交以 `EXTERNAL` 入账绝不反向触发平台下单。

### 1.5 分级实盘权限、一键熔断与 7×24 宿主现实
| 层级 | 允许动作 | 强制凭据与拦截机制 |
| :--- | :--- | :--- |
| **守护 / 投研 / 语义哨兵（AI）** | 查证据、解释持仓影响、提醒、生成买卖草稿 | 工具白名单只暴露读能力与草稿能力；代码层硬拦截任何试图将 `AI_AGENT` / `STRATEGY` 来源直发实盘的调用 |
| **人工确认买/卖** | 对指定实盘账户提交限价买/卖 | 独立确认界面展示账户、标的、方向、数量、限价、预计金额、风险与有效期；绑定全参数与账户版本的一次性确认凭据，改价/改量/过期/账户变更即失效 |
| **确定性硬止损 / 移动止盈** | **仅限对已持有证券执行用户预授权的卖出** | 绑定用户亲手启用的规则版本、`grant_hash`、数量上限、有效期，发送前过第二次实盘硬风控（可卖股数、跌停/价格笼子、单笔/当日限额、熔断状态） |

- **一键熔断（`POST /api/execution/halt`）**：持久化到 DB（重启仍生效），立刻撤销未发授权、阻止新委托并通知桥拒绝旧代次命令；在途与已报委托继续对账；是否撤销已挂订单为独立显式确认动作。
- **7×24 本地宿主透明化**：首屏与授权页明确展示本机监控宿主状态、最后心跳、休眠/断网恢复时刻与覆盖缺口；**唤醒后补公告、补对账，但错过的历史价格触发绝不当作实时信号补发止损**；移动止盈高水位遇休眠/复权/缺口时自动暂停并提示原因。

### 1.6 前端 4+1 守护台架构（严守 `DESIGN.md`）
- **5 个主入口（取代原 8 页）**：
  1. **持仓守护台**（新默认首屏，8:4 非对称栅格：左=按风险紧迫度排序的实盘持仓守护表与手工/文件快录，右=盘前/盘后排雷早报、待确认 Diff、监控宿主与数据健康）；
  2. **盘中哨兵与条件单**（语义提醒 / 模拟执行 / 已授权实盘卖出三类清晰区分，展示高水位、未成交余量、待核对项，一键熔断始终可达）；
  3. **AI 投研与个股排雷**（合并原 `AgentTeamPage` + `StockLabPage`，按 `account_id + symbol` 注入持仓与标的级交易记忆；保留唯一 `AgentTeamPage` 实例与双层 `hidden` SSE 保活，流真中断时 GET 权威会话防重复 POST）；
  4. **账本与纪律复盘**（来源清晰分栏：QMT 成交 / 交割单 / 手工账 / 独立模拟账；复盘引用真实成交与规则 ID，AI 归纳纪律经人确认入长期记忆）；
  5. **系统设置**（彻底拆分“测试模型连通性”“保存基础设置”“实盘授权与桥配置”三个独立动作；旧 `qmt_enabled`/`qmt_gateway_url` 迁移为未授权兼容读）。
- **设计规范同步**：沿用浅色机构风、`224px` 侧栏、`56px` 顶栏、非对称栅格、`.font-num`、A 股红涨绿跌、零 Emoji（风险严重度配图标+文字避免与涨跌色混淆）；同步将 `DESIGN.md` 导航段更新为 `4+1`；同步更新 `docs/roles/qa-experience-officer.md` 移除新手视角。

---

## 2. 串行分阶段施工计划（P0 → P7）

> 符号约定：`B` = `backend/app`，`T` = `backend/tests`，`F` = `frontend/src`。每阶段均可独立新开会话执行并在通过退出验收门禁后再进入下一阶段。

### P0：冻结基线与验证样本
- **前置依赖**：无
- **涉及文件**：
  - 只读确认：`backend/{pyproject.toml,uv.lock}`、`T/{test_monitor_engine.py,test_platform_features.py,test_team_engine.py}`、`frontend/package.json`
  - 新增：`T/test_legacy_contracts.py`（冻结旧路由、旧 `import-text`/`import-image`、模拟执行、5 角色 `/api/team/roster` 与 6 类历史工件载荷样例）
  - 同步更新：`docs/roles/qa-experience-officer.md`（已在本轮同步更新）
- **退出验收清单**：
  - [ ] 隔离环境按锁安装后端依赖，`python -m unittest discover -s tests -p "test_*.py"` 记录原 **62 项**测试全绿基线；
  - [ ] 前端 `npm ci && npm run build` 零报错；
  - [ ] 准备 1 份脱敏旧 `makemoney.db` 副本、3 份脱敏同花顺/券商 CSV·Excel 样例（含持仓快照与交割流水）与 1 份 `test_legacy_contracts.py` 锁定契约。

### P1：账户彻底隔离、Alembic 迁移与本地安全边界
- **前置依赖**：P0
- **涉及文件**：
  - 修改：`backend/{pyproject.toml,uv.lock}`（加 `alembic`、`openpyxl`、`python-multipart`）、`B/core/{database.py,config.py,settings_store.py}`、`B/{main.py,models/entities.py}`、`B/api/routes.py`、`start.ps1`
  - 新增：`backend/alembic.ini`、`backend/migrations/{env.py,script.py.mako,versions/0001_legacy.py,versions/0002_guardian_accounts.py}`、`B/portfolio/accounts.py`、`B/core/runtime_guard.py`（Windows 单实例锁、回环校验、本地会话凭据、SQLite 在线备份）、`start.sh`、`T/test_database_upgrade.py`
- **关键施工要求**：
  - `main.py` 收紧 `allow_origins` 为本机回环源、敏感写接口校验本地会话 Token；`start.ps1` 改 `$PSScriptRoot` 相对路径并区分开发/实盘启动（实盘无 `--reload`）；
  - `AccountState`/`Position` 严格保留给模拟盘，`guardian_accounts` + `account_holdings` 服务真实/手工跟踪账户，旧 `RealHolding` 无损回填映射。
- **退出验收清单**：
  - [ ] 空库、真实旧库副本、重复启动、模拟失败回滚、模拟 `reset`（不伤真实账户）全部测试通过，原持仓数量/ID/止损备注 100% 保留；
  - [ ] 第二实例无法重复启动调度器与桥；非回环 Origin / 无凭据敏感写请求返回 `403`；
  - [ ] 磁盘 SQLite 多连接并发压测（2 分钟连续混合读写）零丢写、零未处理 `database is locked`；原 62 项测试全绿。
- **反模式门禁**：禁止删除旧表/旧列；禁止运行中裸拷贝 `.db` 做备份。

### P2：手工入账、CSV/Excel 两步对账与可插拔 OCR 预留
- **前置依赖**：P1
- **涉及文件**：
  - 新增：`B/portfolio/{imports.py,statements.py,ocr_adapter.py}`、`B/api/guardian_routes.py`、`backend/migrations/versions/0003_imports.py`、`T/test_holding_imports.py`
  - 修改：`B/{main.py,api/platform_routes.py,agents/deepseek_engine.py,models/entities.py}`
- **关键施工要求**：
  - **手工与文件主力**：提供手工单条/批量更新持仓与止损止盈 API；提供 `POST /api/holding-imports/preview`（支持 CSV/XLS/XLSX/文本粘贴/可选图片）与 `POST /api/holding-imports/{id}/confirm`（带 `base_revision` 乐观锁，并发变更返回 `409`）；
  - **可插拔 OCR 预留**：实现 `OCRAdapter` 抽象、`RapidOCRAdapter`（延迟导入，未安装时返回明确 `UNAVAILABLE` 状态不崩溃）、按表头横坐标分列与纵向重叠聚行引擎；旧 `import-image` 经模型能力感知工厂拦截，**确保默认纯文本 DeepSeek 收到的图片请求数为 0**；
  - 交割单支持成交编号去重并保留同日同价同量的合法双成交；截图快照永不反推成交、永不默认批量删除缺失行。
- **退出验收清单**：
  - [ ] 3 类券商 CSV/XLSX/GB18030/UTF-8-BOM 样例（含持仓快照与交割流水、前导零、`="600519"`）100% 准确解析；
  - [ ] 覆盖重复确认幂等、同价同量双成交、截断快照防误删、`base_revision` 冲突返回 `409`、保留既有止损止盈价、QMT 账户不被手工导入覆盖；
  - [ ] 注入 Mock OCR 框验证 2D 列位/聚行解析正确，未装 OCR 包时优雅降级且纯文本 DeepSeek 零图片调用；原 62 项测试全绿。

### P3：6 态排雷证据链、持仓感知早报、单向行动卡与真实复盘
- **前置依赖**：P1（可与 P2 并行开发，联调依赖 P2）
- **涉及文件**：
  - 新增：`B/data/{risk_sources.py,risk_evidence.py}`、`B/portfolio/context.py`（持仓上下文 + 按 `account_id + symbol` 检索 `TradeJournalMemory`）、`B/scheduler/notifications.py`、`backend/migrations/versions/0004_risk_evidence.py`、`T/{test_risk_sources.py,test_guardian_briefings.py}`
  - 修改：`B/{data/market_data.py,agents/deepseek_engine.py,team/tools.py,team/orchestrator.py,scheduler/jobs.py,api/platform_routes.py,api/guardian_routes.py,models/entities.py}`
- **关键施工要求**：
  - 修复 `market_data.py:355` 雷达旧缓存覆写时间与 `deepseek_engine.py:129` 新闻失败误报“无异常”；
  - 落地 5 大风险域（公告/减持/解禁/财务/日频资金流）适配器，按真实上游域共享限流、超时与退避，严格执行 6 态证据落库（`OK / PARTIAL / STALE / RATE_LIMITED / ERROR / UNSUPPORTED`）；
  - `analyze_stock_with_agents`、`tool_get_portfolio_status`、`generate_daily_briefing` 与 `/api/journal/ai-review` 全面接入真实账户持仓、风险证据 ID 与标的级交易记忆；
  - `notifications.py` 实现 `notification_outbox` 同事务入箱、飞书卡片/企微结构化推送、校验 HTTP + 业务码、限次重试、日配额降噪与零 `localhost` 链接。
- **退出验收清单**：
  - [ ] 5 类风险域均有金样与失败注入测试（403/429、超时、HTML 错页、列改名、分页中断、旧缓存、东财/新浪解禁 10,000 倍单位差），**零次误报“未检出”**；
  - [ ] 晨报/晚报显式写明各域覆盖率与证据链接；同账户/交易日/类型调度重跑不重复推送；
  - [ ] 飞书与企微分别验证业务拒绝（非 0 code）、超时与成功终态；原 62 项测试全绿。

### P4：`miniQMT` 独立子进程桥协议、真实适配器与独立仿真器
- **前置依赖**：P1（可与 P2/P3 并行）
- **涉及文件**：
  - 新增：`backend/qmt_bridge/{__init__.py,protocol.py,main.py,xt_adapter.py,simulator.py}`、`B/execution/{bridge_client.py,reconcile.py}`、`backend/migrations/versions/0005_broker_events.py`、`T/{test_bridge_contract.py,test_broker_reconcile.py}`
  - 修改：`B/{execution/broker.py,models/entities.py,main.py}`
- **关键施工要求**：
  - 桥进程通过继承管道或限定当前 Windows 用户的命名管道与主进程通信，具备协议版本、账户绑定、请求 ID、会话代次与心跳；**桥绝不触碰 SQLite**；
  - `xt_adapter.py` 延迟导入 `xtquant`，遵循 `set_relaxed_response_order_enabled(True)`、回调内禁同步查询、短 ASCII `order_remark`（≤20 字符）、`query_*` 返回 `None` 显式区分错误/未知；
  - `simulator.py` 独立进程完整仿真券商账本与手机侧 `EXTERNAL` 成交/撤单，并支持故障注入；
  - `reconcile.py` 实现“启动/重连先订阅缓存增量 → 拉快照合并 → 周期对账 → 收盘固化”，跨日未证订单保持 `UNKNOWN` 待核对。
- **退出验收清单**：
  - [ ] 同一套合同测试打通 `xt_adapter`（注入假 SDK）与 `simulator.py` 独立子进程；
  - [ ] 完整通过回调重复/乱序/丢失、部分成交、断线重连、跨日、`None` 返回、桥崩溃重启及 50 组随机故障事件序列回放，回放后本地与仿真券商账本 100% 一致；
  - [ ] 未安装 `xtquant` 的机器可正常启动轻量版；原 62 项测试全绿。

### P5：分级实盘权限引擎、`OrderIntent` 状态机、确定性条件单与熔断
- **前置依赖**：P4
- **涉及文件**：
  - 新增：`B/execution/{order_service.py,live_risk.py,conditional_orders.py}`、`B/api/execution_routes.py`、`backend/migrations/versions/0006_execution_grants.py`、`T/{test_live_permissions.py,test_execution_recovery.py}`
  - 修改：`B/{main.py,models/entities.py,scheduler/monitor.py,scheduler/jobs.py,quant/risk.py}`（旧 `risk.py` 保持模拟盘契约）
- **关键施工要求**：
  - 落地 3 组独立鉴权入口：`POST /api/execution/intents/{id}/confirm`（人工一次性凭据确认）、`POST /api/conditions/{id}/arm`（用户亲手武装确定性止损/移动止盈卖出规则）、`POST /api/execution/halt`（持久化一键熔断，撤挂单为独立确认动作）；
  - 实盘风控独立于模拟盘，校验真实可卖量、冻结委托、手机在途占用、交易时段/停牌/涨跌停笼子、费用缓冲、单笔/当日限额、仓位与日回撤；限制加仓时放行合法减仓；
  - 15 秒盘中巡检升级为语义哨兵 + 持仓止损/止盈守护 + 休眠/缺口检测（唤醒后不把错过旧价位当实时止损补发）；移动止盈高水位遇休眠/复权/缺口自动暂停告警。
- **退出验收清单**：
  - [ ] 并发双击、额度竞争、人工改价/改量、AI 伪造来源、旧 `PAPER_AUTO` 越权、定时与手动扫描相撞、发送前后杀进程逐项故障注入测试；
  - [ ] 达成 **重复报单 = 0、越权下单 = 0、超限发送 = 0、`UNKNOWN` 委托 100% 可见并阻止冲突重发**；
  - [ ] 休眠恢复与熔断重启持久性验证通过；原 62 项测试全绿。

### P6：前端「4+1 守护官工作台」一次性收口
- **前置依赖**：P2 / P3 / P5（共享组件抽离可在 P0 后提前完成）
- **涉及文件**：
  - 新增：`F/navigation.ts`、`F/monitorFormat.ts`、`F/components/{WorkbenchDialog.tsx,MonitorRuleDialog.tsx,RadarSummary.tsx,HoldingImportDialog.tsx,workbenchStyles.ts}`、`F/pages/{GuardianHomePage.tsx,ResearchHubPage.tsx}`
  - 修改：`DESIGN.md`、`F/{App.tsx,api/client.ts,index.css,components/TeamCards.tsx}`、`F/pages/{AgentTeamPage.tsx,DashboardPage.tsx,MonitorPage.tsx,SettingsPage.tsx,StockLabPage.tsx,StrategyLabPage.tsx,TradeDeskPage.tsx}`（`ScreenerPage.tsx` 与 `StrategyLabPage.tsx` 封存移出主导航）
- **关键施工要求**：
  - 先抽离 `MonitorPage.tsx` / `DashboardPage.tsx` / `StrategyLabPage.tsx` 共享原语与类型，消灭跨页反向依赖；
  - 根部维护类型化 `RouteIntent`，桌面侧栏与移动下拉共用 `4+1` 注册表；顶栏补齐全局 A 股快查框与通道/宿主心跳灯；
  - `GuardianHomePage` 首屏直读 `GET /api/guardian/overview?account_id=...`（上游全断也能展示本地账、陈旧时间戳与重试入口，绝不白屏）；内建极速手工增/改/删持仓、行内编辑止损止盈与文件/预留截图导入弹窗；
  - `ResearchHubPage` 保持 `AgentTeamPage` 唯一实例 + 双层 `hidden` 保活 SSE（流中断 GET 权威会话防重复 POST）；6 类历史工件双入口全部有可达详情视图，**清零 `'screener'`/`'strategy-lab'` 死链跳转**；
  - `SettingsPage` 彻底拆分**测试模型连通性（不保存表单） / 保存基础设置 / 独立实盘授权与熔断面板**；旧 `qmt_enabled` 仅迁移展示为未授权状态。
- **退出验收清单**：
  - [ ] `cd frontend && npm run build`（`tsc -b && vite build`）零错误；
  - [ ] 反模式 Grep 门禁：`F/` 下零 Emoji、零 `Inter` 字体、零 `#000000`、零紫色霓虹渐变、零 `onNavigate('screener' | 'strategy-lab')` 死链、全部数值带 `.font-num`；
  - [ ] 真实浏览器端到端走查（1440px 桌面 + 390px 窄窗）：首屏断网仍展示本地账与健康状态、手工+CSV 两步对账、连续切页 20 次聊天仅发送 1 次 POST、测试模型不改动风控/QMT 配置、6 类历史工件均无白屏。

### P7：全链路整合回归与 0 号用户实盘验收
- **前置依赖**：P2–P6
- **涉及文件**：
  - 新增：`T/test_guardian_e2e.py`
  - 验证入口：通过改造后的 `start.ps1`（Windows）与 `start.sh`（Linux/macOS）实机跑通。
- **退出验收清单**：
  - [ ] 全量后端测试（原 62 项 + P0–P7 新增全部套件）100% PASS，前端构建 100% PASS；
  - [ ] 完整演练断网、系统休眠唤醒、次日冷启动、模拟桥外部成交同步与一键熔断恢复；
  - [ ] **0 号用户交付后实盘影子运行**：创始人连续 **10 个交易日**用手机同花顺下单 + 桌面手工/交割单入账，验证每日排雷早报、盘中飞书/企微行动卡与盘后纪律复盘，每笔账实差异 100% 可解释并留痕。

---

## 3. 明确延后至 Wave 2 的非关键路径 Backlog（防 Wave 1 膨胀）

为确保 Wave 1 聚焦 0 号用户闭环与实盘安全底座，以下高成本项**明确延后到 Wave 2（面向前 30–50 外部种子用户发版前补齐）**：

1. **Windows 凭据管理器（DPAPI / `keyring`）**：Wave 1 使用本地 SQLite 脱敏存储 + 禁止前端回显明文 + 回环 Token 防护；Wave 2 接入系统凭据库托管 BYOK 与 Webhook 密钥。
2. **前端自动化测试框架（Playwright / Vitest）**：Wave 1 以 `tsc -b && vite build` + 反模式扫描 + 真实浏览器 E2E 走查验收；Wave 2 引入前端自动化回归套件。
3. **本地离线 OCR 模型打包与 200 张多券商截图大基准验收**：Wave 1 已完成可插拔 `OCRAdapter` 与表格结构化代码架构；Wave 2 预置校验哈希的 RapidOCR 模型权重并在至少 200 张多券商脱敏截图（2,000 行）上验收整行匹配 >95% 与 P95 ≤5 秒。
4. **长时极限压测**：Wave 2 外部发版前补齐 30 分钟磁盘并发长跑与 1,000 组故障事件压测。
5. **飞书长连接双向机器人与 Windows 一键 `.exe` 安装包**。
6. **真实券商 `miniQMT` 真机签收**（SDK/ABI、手机同花顺两端延迟实测、备注回显、撤单与部分成交全链路签收后，方对该券商组合开放商业实盘开关）。
