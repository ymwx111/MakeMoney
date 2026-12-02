# Design System: MakeMoney (A-Share AI Investment Research & Trading Workbench)

## 1. Visual Theme & Atmosphere
A crisp, light-mode institutional research and quantitative trading workbench. The atmosphere is calm, editorial, and data-disciplined — inspired by modern financial intelligence tools and high-precision Swiss typography rather than noisy retail trading apps.
- **Density:** Balanced-to-Focused (6/10) — dense enough to scan market indices, holdings, AI debate conclusions, and risk checks at a glance, with generous breathing room around long-form AI research reports.
- **Variance:** Structured Asymmetric (5/10) — left persistent navigation rail (224px), asymmetric main workspace splits (e.g., 7:5 or 8:4 grids for chart + AI thesis, never generic 3-equal-card marketing rows).
- **Motion:** Fluid & Restrained (4/10) — crisp state transitions, tactile button feedback, subtle shimmer skeletons. Zero gimmicky animations.

## 2. Color Palette & Roles
Strict cool-neutral Slate/Zinc foundation with a single calibrated institutional accent and **strict China A-share market semantics (Red = Up/Bullish, Green = Down/Bearish)**:

- **Alabaster Canvas** (`#F8FAFC`) — Primary application background surface
- **Pure Paper Surface** (`#FFFFFF`) — Elevated workbench cards, modals, input fields, sidebar
- **Subtle Tint Surface** (`#F1F5F9`) — Table headers, secondary panels, inactive pill fills
- **Charcoal Ink** (`#18181B`) — Primary headings, key prices, table values (never pure `#000000`)
- **Slate Secondary** (`#52525B`) — Body prose, AI report paragraphs, labels
- **Muted Steel** (`#71717A`) — Timestamps, stock codes, secondary metadata, axis ticks
- **Hairline Border** (`#E4E4E7`) — 1px structural dividers, card outlines, table row borders
- **Institutional Cobalt** (`#1D4ED8`) — Single primary accent for CTAs, active nav indicators, focus rings, interactive links (hover `#1E40AF`, subtle tint `#EFF6FF`)

### A-Share Semantic Market Colors (Strict Convention)
- **A-Share Bullish Red** (`#DC2626`, soft tint `#FEF2F2`) — Price up, positive return, buy signal, bullish researcher thesis
- **A-Share Bearish Green** (`#059669`, soft tint `#ECFDF5`) — Price down, negative return, sell signal, bearish researcher thesis
- **Neutral Amber** (`#D97706`, soft tint `#FFFBEB`) — Risk warnings, hold/watch status, pending human confirmation

## 3. Typography Rules
- **Display & UI Sans:** `Geist`, `"PingFang SC"`, `"Microsoft YaHei"`, `"Noto Sans SC"`, sans-serif — Track-tight (`-0.02em`) on headings, hierarchy driven by weight (`600`/`700`) and color contrast rather than oversized fonts.
- **Body Prose (AI Research Reports):** Relaxed line-height (`1.65`), `14px` base size, max readable width `68ch` for debate and strategy diagnosis text.
- **Monospace & Financial Numerals:** `JetBrains Mono`, `Geist Mono`, monospace with `font-variant-numeric: tabular-nums` enforced on **every** price, percentage change, volume, P&L, Sharpe ratio, stock ticker, and timestamp.
- **Banned:** `Inter`, generic serif fonts, pure black text, gradient headline text.

## 4. Component Stylings
- **Buttons:** Flat geometry (`rounded-lg`, `8px`), no outer glow. Primary CTA uses Institutional Cobalt (`#1D4ED8`) with white text and tactile `-1px` active feedback. Secondary uses Pure Paper (`#FFFFFF`) with Hairline Border (`#E4E4E7`). Destructive/Reject uses subtle red outline.
- **Cards & Panels:** Clean `12px` (`rounded-xl`) corners, `1px solid #E4E4E7`, ultra-subtle shadow (`0 1px 2px rgba(15,23,42,0.04)`). Inside dense tables or metric strips, prefer `1px` dividers over nested cards.
- **Risk Guard Banner:** Inline structured checklist strip with deterministic pass/warn/block badges (Green check / Amber warn / Red hard-block) directly inside every Trade Proposal card.
- **Multi-Agent Debate View:** Two-column asymmetric comparison (Bullish Thesis tinted `#FEF2F2` border vs Bearish Thesis tinted `#ECFDF5` border) topped by an Executive Summary & Portfolio Manager JSON Verdict bar.
- **Inputs & Controls:** Explicit label above input, `8px` radius, Cobalt focus ring (`ring-2 ring-blue-600/20 border-blue-600`).
- **Loaders:** Skeletal shimmer bars matching chart/table geometry; no generic full-screen spinners.

## 5. Layout Principles
- The 4+1 Personal Holdings Guardian Workbench shares one navigation registry between the persistent `224px` desktop sidebar and the mobile dropdown.
  1. 持仓守护台 (`guardian-home`) — default home for local holdings, evidence freshness, imports, and execution alerts.
  2. 盘中哨兵与条件单 (`monitor`) — monitoring rules, alerts, and deterministic sell protection.
  3. AI 投研与个股排雷 (`research-hub`) — team chat and stock research, with streaming preserved during navigation.
  4. 账本与纪律复盘 (`trade-desk`) — real ledger, discipline journal, and separate paper desk.
  5. 系统设置 (`settings`) — basic settings, transient model testing, and independent live execution controls.
- The `56px` desktop utility bar includes global A-share search and host, monitor, and execution status. The mobile header wraps search beneath navigation and status.
- Asymmetric CSS Grid workspaces (`12-column` grid, e.g., `col-span-8` chart + `col-span-4` thesis/controls), collapsing cleanly to single column below `768px`.
- Max content width `1440px` centered inside the main scrollable viewport (`min-h-[100dvh]`).

## 6. Motion & Interaction
- Crisp `150ms–200ms` CSS transitions exclusively on `transform`, `opacity`, `background-color`, and `border-color`.
- Subtle pulsing dot only for active live/running AI agent jobs or scheduled task execution.

## 7. Anti-Patterns (Strictly Banned)
- No emojis anywhere in UI chrome (use crisp 1.5px stroke Lucide icons).
- No purple/neon AI gradients or dark-mode glassmorphism glows.
- No US-style green-up/red-down colors (strictly A-share red-up / green-down).
- No fabricated metrics or fake placeholder statistics on dashboards (show real empty states when no trades/runs exist).
- No `Inter` font, no pure `#000000`.
