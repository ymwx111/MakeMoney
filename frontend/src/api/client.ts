export interface MarketIndex {
  symbol: string
  name: string
  price: number
  change: number
  change_pct: number
  volume: number
}

export interface RiskCheckItem {
  rule: string
  status: 'PASS' | 'WARN' | 'BLOCK'
  detail: string
}

export interface TradeProposal {
  id: number
  symbol: string
  name: string
  side: 'BUY' | 'SELL'
  source: string
  suggested_price: number
  suggested_quantity: number
  stop_loss_price: number | null
  take_profit_price: number | null
  confidence: number
  rationale: string
  risk_passed: boolean
  risk_level: 'PASS' | 'WARN' | 'BLOCK'
  risk_checks: RiskCheckItem[]
  status: 'PENDING' | 'CONFIRMED' | 'REJECTED' | 'EXPIRED'
  human_note: string
  created_at: string
}

export interface AnalysisReport {
  id: number
  symbol: string
  name: string
  trade_date: string
  latest_price: number
  change_pct: number
  rating: string
  confidence: number
  score: number
  technical_summary: string
  fundamental_summary: string
  sentiment_summary: string
  bull_thesis: string
  bear_thesis: string
  final_verdict: string
  risk_warnings: string
  suggested_action: string
  entry_price_low: number | null
  entry_price_high: number | null
  stop_loss_price: number | null
  take_profit_price: number | null
  suggested_position_pct: number
  model_used: string
  indicators: Record<string, any>
  created_at: string
}

export interface PositionItem {
  id: number
  symbol: string
  name: string
  quantity: number
  available_quantity: number
  avg_cost: number
  last_price: number
  market_value: number
  unrealized_pnl: number
  unrealized_pnl_pct: number
  last_buy_date: string
}

export interface AccountSummary {
  account_name: string
  broker_mode: string
  initial_capital: number
  cash: number
  market_value: number
  total_equity: number
  total_pnl: number
  total_pnl_pct: number
  realized_pnl: number
  position_ratio_pct: number
  positions: PositionItem[]
}

export interface WatchlistRow {
  symbol: string
  name: string
  industry: string
  group_name: string
  price: number
  change_pct: number
  latest_report: AnalysisReport | null
}

export interface DashboardData {
  market_session: { status: string; label: string }
  llm_configured: boolean
  llm_provider: string
  llm_fast_model: string
  llm_reasoning_model: string
  indices: MarketIndex[]
  account: AccountSummary
  watchlist: WatchlistRow[]
  pending_proposals: TradeProposal[]
  scheduler_logs: { id: number; job_name: string; status: string; summary: string; created_at: string }[]
}

export interface KlineBar {
  time: string
  open: number
  high: number
  low: number
  close: number
  volume: number
  ma5: number
  ma20: number
  ma60: number
}

export interface StockOverview {
  symbol: string
  name: string
  in_watchlist: boolean
  spot: Record<string, any>
  indicators: Record<string, any>
  kline: KlineBar[]
  news: { title: string; content: string; time: string; source: string; url: string }[]
  reports: AnalysisReport[]
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  })
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`
    try {
      const err = await res.json()
      if (err.detail) msg = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail)
    } catch {
      // ignore
    }
    throw new Error(msg)
  }
  return res.json()
}

export const api = {
  getDashboard: () => request<DashboardData>('/api/dashboard'),
  runDailyAnalysis: () => request<any>('/api/scheduler/run-daily', { method: 'POST' }),

  searchStocks: (q: string) => request<{ items: any[] }>(`/api/stocks/search?q=${encodeURIComponent(q)}`),
  addWatchlist: (payload: { symbol: string; name?: string; industry?: string }) =>
    request<any>('/api/watchlist', { method: 'POST', body: JSON.stringify(payload) }),
  removeWatchlist: (symbol: string) =>
    request<any>(`/api/watchlist/${encodeURIComponent(symbol)}`, { method: 'DELETE' }),

  getStockOverview: (symbol: string, days = 180) =>
    request<StockOverview>(`/api/stocks/${encodeURIComponent(symbol)}/overview?days=${days}`),
  analyzeStock: (symbol: string, createProposal = true) =>
    request<{ report: AnalysisReport; proposal: TradeProposal | null }>(
      `/api/stocks/${encodeURIComponent(symbol)}/analyze`,
      { method: 'POST', body: JSON.stringify({ create_proposal: createProposal }) }
    ),

  getScreenerPresets: () => request<{ presets: any[] }>('/api/screener/presets'),
  runScreener: (payload: any) =>
    request<{ preset_name: string; quant_candidates: any[]; ai_picks: any[] }>('/api/screener/run', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getRecommendations: () => request<{ stats: any; items: any[] }>('/api/recommendations'),
  refreshRecommendations: () => request<{ refreshed: number }>('/api/recommendations/refresh', { method: 'POST' }),

  getStrategyTemplates: () => request<{ templates: any[] }>('/api/strategies/templates'),
  runBacktest: (payload: any) =>
    request<any>('/api/strategies/backtest', { method: 'POST', body: JSON.stringify(payload) }),
  getBacktestRuns: () => request<{ items: any[] }>('/api/strategies/runs'),

  getTradesOverview: () =>
    request<{ account: AccountSummary; proposals: TradeProposal[]; orders: any[] }>('/api/trades/overview'),
  createProposal: (payload: any) =>
    request<TradeProposal>('/api/trades/proposals', { method: 'POST', body: JSON.stringify(payload) }),
  confirmProposal: (id: number, payload: { price?: number; quantity?: number; note?: string }) =>
    request<any>(`/api/trades/proposals/${id}/confirm`, { method: 'POST', body: JSON.stringify(payload) }),
  rejectProposal: (id: number, reason: string) =>
    request<any>(`/api/trades/proposals/${id}/reject`, { method: 'POST', body: JSON.stringify({ reason }) }),
  resetAccount: (initialCapital: number) =>
    request<any>('/api/trades/account/reset', {
      method: 'POST',
      body: JSON.stringify({ initial_capital: initialCapital }),
    }),

  getSettings: () => request<any>('/api/settings'),
  updateSettings: (payload: any) =>
    request<any>('/api/settings', { method: 'PUT', body: JSON.stringify(payload) }),
  testLlm: () => request<{ ok: boolean; model: string; reply: string }>('/api/settings/test-llm', { method: 'POST' }),
  getLlmModels: () => request<{ source: string; models: string[] }>('/api/settings/models'),
}

export function fmtPct(val: number | null | undefined, showSign = true): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '--'
  const sign = showSign && val > 0 ? '+' : ''
  return `${sign}${val.toFixed(2)}%`
}

export function pctClass(val: number | null | undefined): string {
  if (val === null || val === undefined || val === 0) return 'ashare-flat'
  return val > 0 ? 'ashare-up' : 'ashare-down'
}

export function ratingMeta(rating?: string): { label: string; cls: string } {
  switch ((rating || '').toUpperCase()) {
    case 'STRONG_BUY':
      return { label: '强烈看多', cls: 'bg-red-50 text-red-700 border-red-200' }
    case 'BUY':
      return { label: '建议买入', cls: 'bg-red-50 text-red-600 border-red-200' }
    case 'HOLD':
      return { label: '中性持有', cls: 'bg-amber-50 text-amber-700 border-amber-200' }
    case 'REDUCE':
      return { label: '逢高减仓', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' }
    case 'SELL':
      return { label: '建议卖出', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' }
    default:
      return { label: '未评级', cls: 'bg-zinc-100 text-zinc-600 border-zinc-200' }
  }
}
