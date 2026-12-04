# MakeMoney

A 股 AI 投研对话、实时盯盘、个人持仓复盘与策略回测一体工作台。

- **在线体验（Cloudflare Workers BYOK 版）**：打开后在「系统设置 → 模型与智能体」填入自己的大模型 API Key 即可使用（密钥与持仓仅保存在当前浏览器本地）。
- **双部署形态**：
  1. **Cloudflare Workers 免费云端版（BYOK）**：零服务器成本、全天候公网访问、服务端零密钥存储、访客数据按浏览器完全隔离。
  2. **本地完整版（FastAPI + SQLite + Vite）**：数据持久化在本地 SQLite，适合高频盯盘、本地实盘/模拟账本与可选 AgentTeams 扩展。

---

## 核心特性

- **统一投研工作台**：左侧极简导航（投研对话 / 账本与复盘 / 模拟与策略 / 系统设置），右侧三模式停靠栏（画布 / A 股大盘 / 我的持仓），边盯盘边对话分析。
- **实时 A 股行情与图表**：上证指数、深证成指、创业板指、科创50、两市成交额与板块涨跌，支持个股分时走势与多周期前复权日 K（MA5/20/60）。
- **A 股策略回测**：内置双均线趋势跟踪等模板，按 A 股规则模拟（T+1、整手 100 股、涨跌停约束、佣金与卖出印花税），输出净值对比曲线与逐笔成交记录。
- **隐私与安全（BYOK）**：云端版无任何硬编码或环境变量 API Key；访客密钥、持仓、提醒规则与对话记录均仅存于各自浏览器的 `localStorage`；Worker 端仅做无状态 HTTPS 转发，强制校验公网 HTTPS Base URL 并内置 DNS/SSRF 与重定向拦截。

---

## 方式一：免费部署到自己的 Cloudflare Workers（推荐）

无需服务器、无需信用卡，使用 Cloudflare **Workers Free** 套餐（静态资源无限免费 + 每日 100,000 次 API 请求免费，超限仅限流不扣费）。

### 环境要求

- [Node.js](https://nodejs.org/) 20+
- 一个免费的 [Cloudflare](https://dash.cloudflare.com/) 账号

### 部署步骤

```bash
# 1. 克隆仓库
git clone https://github.com/ymwx111/MakeMoney.git
cd MakeMoney

# 2. 构建云端 BYOK 版前端静态资源（输出到 frontend/dist）
cd frontend
npm install
npm run build:cloud

# 3. 构建并部署 Cloudflare Worker + 静态资源
cd ../cloudflare
npm install
npm run build:worker
npx wrangler login
npx wrangler deploy
```

部署完成后，终端会输出你的公网访问地址（例如 `https://makemoney.<你的子域名>.workers.dev`）。如需自定义 Worker 名称，修改 `cloudflare/wrangler.jsonc` 中的 `"name"` 即可。

### 首次使用配置大模型

1. 打开部署后的网址，点击左下角 **「系统设置 → 模型与智能体」**。
2. 选择预设服务商（支持 DeepSeek、OpenAI、阿里百炼 Qwen、Moonshot Kimi、智谱 GLM、Gemini OpenAI 兼容、MiniMax 或任意自定义 OpenAI 兼容公网 HTTPS 接口），填入你自己的 `API Key` 并保存。
3. 可点击「拉取模型」与「测试连接」验证，随后即可在 **「投研对话」** 开启多智能体分析（还支持为投研经理、行情分析师、量化研究员、风控顾问分别指定不同模型）。

---

## 方式二：本地完整部署（FastAPI + SQLite + Vite）

适合需要在本机持久化存储历史账本与交易复盘的场景。

### 环境要求

- Python 3.12+（推荐使用 [uv](https://docs.astral.sh/uv/)）
- Node.js 20+

### 启动后端

```bash
cd backend
uv sync
uv run uvicorn app.main:app --reload --port 8000
```

### 启动前端

新开一个终端窗口：

```bash
cd frontend
npm install
npm run dev
```

浏览器访问 `http://127.0.0.1:5173`，同样在 **「系统设置」** 中配置你自己的大模型接口即可使用。

---

## 目录结构

```text
MakeMoney/
├── frontend/      # React 18 + TypeScript + Tailwind CSS v4 + Vite 6 前端（支持本地版与 VITE_CLOUD_MODE=1 云端 BYOK 版）
├── cloudflare/    # 无状态 Cloudflare Workers 边缘后端（A 股实时行情、策略回测、BYOK SSE 代理与静态资源托管）
├── backend/       # Python FastAPI + SQLite 本地完整后端
└── docs/          # 架构与产品文档
```

## 开发与验证命令

```bash
# Cloudflare Worker 类型检查与单元测试
cd cloudflare && npm run typecheck && npm run test

# 前端本地版与云端版双模式构建检查
cd frontend && npm run build && npm run build:cloud

# 本地后端单元测试
cd backend && uv run python -m unittest discover -s tests -p "test_*.py"
```
