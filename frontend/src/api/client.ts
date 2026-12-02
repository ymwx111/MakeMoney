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

export interface TeamRosterMember {
  name: string
  tier: 'reasoning' | 'fast'
  aliases: string[]
  tools: string[]
}

export interface TeamRosterResponse {
  roster: Record<string, TeamRosterMember>
  llm_fast_model: string
  llm_reasoning_model: string
  llm_configured: boolean
}

export interface TeamSession {
  id: number
  title: string
  created_at: string
  updated_at: string
}

export interface TeamToolCall {
  tool: string
  args: Record<string, any>
  summary: string
}

export interface TeamCard {
  type: 'stock_snapshot' | 'screener_result' | 'backtest_run' | 'trade_proposal' | 'monitor_rule' | 'market_radar' | (string & {})
  title: string
  data: Record<string, any>
}

export interface TeamMessage {
  id: number
  session_id: number
  sender_role: string
  sender_name: string
  content: string
  tool_calls: TeamToolCall[]
  cards: TeamCard[]
  created_at: string
}

export interface TeamArtifact {
  id: number
  session_id: number
  artifact_type: string
  title: string
  ref_id: string
  payload: Record<string, any>
  created_at: string
}

export interface TeamPlanEvent {
  thought: string
  tasks: { id: string; agent: string; instruction: string; tool: string; args: Record<string, any> }[]
}

export interface TeamSessionDetail {
  session: TeamSession
  messages: TeamMessage[]
  artifacts: TeamArtifact[]
}

export type ExecutionMode = 'NOTIFY_ONLY' | 'PAPER_AUTO'
type ActiveStatus = 'ACTIVE' | 'PAUSED'
export type MonitorRuleType = 'PRICE_BELOW' | 'PRICE_ABOVE' | 'CHANGE_PCT_BELOW' | 'CHANGE_PCT_ABOVE'

export interface MonitorRuleInput {
  symbol: string
  rule_type: MonitorRuleType
  threshold: number
  action_side: 'BUY' | 'SELL' | 'ALERT'
  quantity: number
  execution_mode: ExecutionMode
  note: string
}

export interface MonitorRule extends MonitorRuleInput {
  id: number
  name: string
  status: ActiveStatus | 'TRIGGERED'
  current_price?: number | null
  current_change_pct?: number | null
  distance_pct?: number | null
}

export interface MonitorStatus {
  is_trading_time: boolean
  active_rules_count: number
  unread_alerts_count: number
  interval_seconds: number
}

export interface MonitorAlert {
  id: number
  symbol: string
  name: string
  severity: 'SUCCESS' | 'BLOCK' | 'WARN' | 'INFO'
  trigger_price: number
  change_pct: number
  message: string
  is_read: boolean
  created_at: string
}

export interface MarketRadar {
  updated_at: string
  source: string
  sentiment_score: number
  sentiment_label: string
  advancing: number
  declining: number
  flat: number
  limit_up: number
  limit_down: number
  top_sectors: { name: string; change_pct: number }[]
}

export interface HoldingInput {
  symbol: string
  name?: string
  broker_name: string
  quantity: number
  avg_cost: number
  stop_loss_price?: number | null
  take_profit_price?: number | null
  notes?: string
}

export interface RealHolding extends HoldingInput {
  id: number
  name: string
  stop_loss_price: number | null
  take_profit_price: number | null
  current_price: number | null
  current_change_pct: number | null
  market_value: number | null
  unrealized_pnl: number | null
  unrealized_pnl_pct: number | null
  stop_loss_hit: boolean
}

interface HoldingImportResult {
  parsed: HoldingInput[]
  saved_count: number
}

export type BriefingKind = 'MORNING' | 'EVENING'
export interface DailyBriefing {
  id: number
  kind: BriefingKind
  trade_date: string
  title: string
  content: string
  created_at: string
}

export interface DeploymentInput {
  strategy_id: 'dual_ma' | 'macd_volume' | 'boll_reversion' | 'rsi_trend'
  strategy_name?: string
  symbol: string
  stock_name: string
  params: Record<string, number>
  allocated_capital: number
  execution_mode: ExecutionMode
}

export interface DeployedStrategy extends DeploymentInput {
  id: number
  strategy_name: string
  status: ActiveStatus
  last_signal: string
  last_signal_reason: string
  last_checked_at: string | null
}

export type JournalCategory = 'DISCIPLINE' | 'MISTAKE' | 'WIN_PATTERN' | 'PREFERENCE'
export interface JournalInput {
  category: JournalCategory
  title: string
  content: string
}

export interface JournalMemory extends JournalInput {
  id: number
  symbol: string
  source: 'USER' | 'AI_REVIEW'
  created_at: string
}

const chinaTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})

export function formatProposalSource(source?: string): string {
  switch (source) {
    case 'MONITOR_RULE': return '盘中条件单'
    case 'AI_AGENT': return 'AI 投研'
    case 'STRATEGY': return '自动策略'
    case 'MANUAL': return '手动提案'
    default: return '来源未知'
  }
}

export function fmtChinaTime(value: string): string {
  return chinaTime.format(new Date(value))
}

export function fmtYuan(value: number | null | undefined, signed = false): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const sign = value < 0 ? '-' : signed && value > 0 ? '+' : ''
  return `${sign}¥${Math.abs(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

async function requestError(res: Response): Promise<Error> {
  let msg = `请求失败 (${res.status})`
  try {
    const err = await res.json()
    if (err.detail) msg = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail)
  } catch {
    // Keep the HTTP status when there is no JSON detail.
  }
  return new Error(msg)
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    ...init,
  })
  if (!res.ok) throw await requestError(res)
  return res.json()
}

export async function streamTeamChat(
  sessionId: number,
  message: string,
  onEvent: (event: string, data: any) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`/api/team/sessions/${sessionId}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message }),
    signal,
  })
  if (!res.ok) throw await requestError(res)
  if (!res.body) throw new Error('投研会话未返回事件流')

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  function dispatch(frame: string) {
    let event = 'message'
    const data: string[] = []
    for (const line of frame.split(/\r?\n/)) {
      if (line.startsWith('event:')) event = line.slice(6).trim() || 'message'
      if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
    }
    if (data.length) onEvent(event, JSON.parse(data.join('\n')))
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let boundary = /\r?\n\r?\n/.exec(buffer)
      while (boundary) {
        dispatch(buffer.slice(0, boundary.index))
        buffer = buffer.slice(boundary.index + boundary[0].length)
        boundary = /\r?\n\r?\n/.exec(buffer)
      }
    }
    buffer += decoder.decode()
    if (buffer.trim()) dispatch(buffer)
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

export const api = {
  getDashboard: () => request<DashboardData>('/api/dashboard'),
  runDailyAnalysis: () => request<any>('/api/scheduler/run-daily', { method: 'POST' }),

  getMonitorStatus: (signal?: AbortSignal) => request<MonitorStatus>('/api/monitor/status', { signal }),
  listMonitorRules: () => request<MonitorRule[]>('/api/monitor/rules'),
  createMonitorRule: (payload: MonitorRuleInput) =>
    request<MonitorRule>('/api/monitor/rules', { method: 'POST', body: JSON.stringify(payload) }),
  setMonitorRuleStatus: (id: number, status: ActiveStatus) =>
    request<MonitorRule>(`/api/monitor/rules/${id}`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  deleteMonitorRule: (id: number) => request<{ ok: boolean }>(`/api/monitor/rules/${id}`, { method: 'DELETE' }),
  scanMonitorNow: () => request<
    { skipped: false; checked_rules: number; triggered_rules: number; anomalies: number } |
    { skipped: true; reason: string }
  >('/api/monitor/scan-now', { method: 'POST' }),
  listMonitorAlerts: () => request<MonitorAlert[]>('/api/monitor/alerts'),
  markMonitorAlertsRead: () => request<{ ok: boolean }>('/api/monitor/alerts/read-all', { method: 'POST' }),

  getMarketRadar: (signal?: AbortSignal) => request<MarketRadar>('/api/market/radar', { signal }),
  listRealHoldings: (signal?: AbortSignal) => request<RealHolding[]>('/api/real-holdings', { signal }),
  createRealHolding: (payload: HoldingInput) =>
    request<HoldingInput & { id: number }>('/api/real-holdings', { method: 'POST', body: JSON.stringify(payload) }),
  updateRealHolding: (id: number, payload: Partial<HoldingInput>) =>
    request<HoldingInput & { id: number }>(`/api/real-holdings/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteRealHolding: (id: number) => request<{ ok: boolean }>(`/api/real-holdings/${id}`, { method: 'DELETE' }),
  importHoldingsText: (payload: { text: string; broker_name: string; auto_save?: boolean }) =>
    request<HoldingImportResult>('/api/real-holdings/import-text', { method: 'POST', body: JSON.stringify(payload) }),
  importHoldingsImage: (payload: { image_base64: string; broker_name: string; auto_save?: boolean }) =>
    request<HoldingImportResult>('/api/real-holdings/import-image', { method: 'POST', body: JSON.stringify(payload) }),

  listBriefings: (kind?: BriefingKind, limit = 30) =>
    request<DailyBriefing[]>(`/api/briefings?limit=${limit}${kind ? `&kind=${kind}` : ''}`),
  generateBriefing: (kind: BriefingKind) =>
    request<DailyBriefing>('/api/briefings/generate', { method: 'POST', body: JSON.stringify({ kind }) }),

  listDeployedStrategies: () => request<DeployedStrategy[]>('/api/strategies/deployed'),
  deployStrategy: (payload: DeploymentInput) =>
    request<DeployedStrategy>('/api/strategies/deployed', { method: 'POST', body: JSON.stringify(payload) }),
  setDeployedStrategyStatus: (id: number, status: ActiveStatus) =>
    request<DeployedStrategy>(`/api/strategies/deployed/${id}`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  deleteDeployedStrategy: (id: number) => request<{ ok: boolean }>(`/api/strategies/deployed/${id}`, { method: 'DELETE' }),
  scanDeployedStrategies: () => request<{ checked_strategies: number; proposals_created: number; orders_executed: number }>(
    '/api/strategies/deployed/scan-all', { method: 'POST' },
  ),

  listJournal: (signal?: AbortSignal) => request<JournalMemory[]>('/api/journal', { signal }),
  createJournalMemory: (payload: JournalInput) =>
    request<JournalMemory>('/api/journal', { method: 'POST', body: JSON.stringify(payload) }),
  deleteJournalMemory: (id: number) => request<{ ok: boolean }>(`/api/journal/${id}`, { method: 'DELETE' }),
  reviewJournal: () => request<{ review: string; model_used: string; memory: JournalMemory | null }>(
    '/api/journal/ai-review', { method: 'POST', body: JSON.stringify({ auto_save: true }) },
  ),

  getTeamRoster: (signal?: AbortSignal) => request<TeamRosterResponse>('/api/team/roster', { signal }),
  listTeamSessions: (signal?: AbortSignal) => request<TeamSession[]>('/api/team/sessions', { signal }),
  createTeamSession: (title?: string, signal?: AbortSignal) =>
    request<TeamSession>('/api/team/sessions', { method: 'POST', body: JSON.stringify({ title }), signal }),
  deleteTeamSession: (id: number, signal?: AbortSignal) =>
    request<{ deleted: boolean }>(`/api/team/sessions/${id}`, { method: 'DELETE', signal }),
  getTeamSession: (id: number, signal?: AbortSignal) =>
    request<TeamSessionDetail>(`/api/team/sessions/${id}`, { signal }),
  streamTeamChat,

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
  diagnoseBacktestRun: (runId: number) =>
    request<{ id: number; ai_diagnosis: string }>(`/api/strategies/runs/${runId}/diagnose`, { method: 'POST' }),

  getTradesOverview: () =>
    request<{ account: AccountSummary; proposals: TradeProposal[]; orders: any[] }>('/api/trades/overview'),
  directTrade: (payload: { symbol: string; name?: string; side: 'BUY' | 'SELL'; price: number; quantity: number; rationale?: string }) =>
    request<
      { risk: { risk_passed: boolean; risk_level: RiskCheckItem['status']; checks: RiskCheckItem[] } } &
      ({ executed: false } | { executed: true; order_id: number; account: AccountSummary })
    >('/api/trades/direct', { method: 'POST', body: JSON.stringify(payload) }),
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
