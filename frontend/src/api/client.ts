import { beginCloudChat, buildCloudLlmPayload, cloudApi, isCloudMode, overlayStockOverview, saveCloudChatEvent, type CloudLlmTarget } from './cloudStore'

export { isCloudMode }
export type {
  GuardianHoldingRecord, HoldingImportInput, HoldingImportConfirmation, MonitorRulePatch,
  JournalScope, JournalReviewInput, WatchlistItem,
}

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

interface WatchlistItem {
  id: number
  symbol: string
  name: string
  industry: string
  group_name: string
  notes: string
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

export interface QuickStock {
  symbol: string
  name: string
}

export interface QuickStockQuote {
  price: number
  change_pct?: number | null
  open?: number | null
  previous_close?: number | null
  high?: number | null
  low?: number | null
  turnover_rate?: number | null
  amount?: number | null
  pe_ttm?: number | null
  pb?: number | null
  mv_billion?: number | null
  as_of: string
}

export interface QuickStockProfileData extends QuickStock {
  exchange: string
  board: string
  industry: string | null
  listing_date: string | null
  profile_source: string
  profile_checked_at: string | null
  quote: QuickStockQuote | null
  quote_source: string | null
  quote_cached: boolean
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

export interface AgentTeamsAgent {
  name: string
  ready: boolean
  phase: string | null
  model: string | null
  model_provider: string | null
  runtime: string | null
  matrix_user_id: string | null
  identity?: string | null
  agent_status?: string | null
  mcp_servers?: string[]
}

export interface AgentTeamsProvider {
  name: string
  type: string
  protocol: string | null
  base_url: string
  token_count: number
  model_mapping: Record<string, string>
}

export interface AgentTeamsMcp {
  name: string
  gateway_state: string | null
  transport: string | null
  authorized_workers: string[]
  tool_count: number
  url: string
}

export interface AgentTeamsStatus {
  connected: boolean
  matrix_ready: boolean
  primary_enabled: boolean
  error: string | null
  dashboard_url: string
  higress_console_url: string
  element_url: string
  manager: AgentTeamsAgent | null
  workers: AgentTeamsAgent[]
  providers: AgentTeamsProvider[]
  mcps: AgentTeamsMcp[]
}

interface AgentTeamsProviderInput {
  name: string
  type: string
  protocol: 'openai/v1' | 'original'
  api_key?: string
  base_url?: string
  verify_model?: string
  model_mapping?: Record<string, string>
  update?: boolean
}

interface AgentTeamsAgentPatch {
  model?: string
  model_provider?: string
  runtime?: string
  identity?: string
  state?: 'Running' | 'Sleeping' | 'Stopped'
}

interface AgentTeamsWorkerInput {
  name: string
  identity: string
  runtime: string
  model: string
  model_provider?: string
  soul_text?: string
  bind_makemoney_mcp?: boolean
}

interface AgentTeamsVerification {
  ok: boolean
  message: string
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
  turn_id?: number
  account_id?: number | null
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

export interface ChartContext {
  start_date?: string
  end_date?: string
  date?: string
  metric?: string
}

export interface TeamChatOptions {
  workspace?: boolean
  focus_symbol?: string
  focus_days?: number
  focus_range?: { start_date: string; end_date: string }
  account_id?: number
  artifact_id?: number
  chart_context?: ChartContext
  run_spec?: Record<string, unknown>
  client_request_id?: string
}

export interface IntradayPoint {
  timestamp: number
  date: string
  time: string
  price: number
  avg_price: number
  volume: number
  change_pct: number | null
}

export interface LiveQuoteTick {
  symbol: string
  name: string
  price: number
  prev_close: number | null
  open: number | null
  high: number | null
  low: number | null
  volume: number | null
  amount: number | null
  change: number | null
  change_pct: number | null
  date: string
  as_of: string
  is_trading_time: boolean
  source: string
}

export interface LiveQuotesResponse { quotes: Record<string, LiveQuoteTick> }

export interface IntradayChartResponse {
  symbol: string
  span: '1d' | '5d'
  points: IntradayPoint[]
  quote: (LiveQuoteTick & { is_live: boolean }) | null
  source: string
}

export interface IndexIntradayResponse extends IntradayChartResponse {
  code: string
  name: string
}

export interface QuickStockChart {
  symbol: string
  bars: { date: string; open: number; high: number; low: number; close: number; volume: number | null;
    ma5?: number | null; ma20?: number | null; ma60?: number | null; pct_chg?: number | null; is_intraday?: boolean }[]
  metadata: { source: string; actual_start: string | null; actual_end: string | null; as_of: string;
    adjustment: string; volume_unit: string; stale: boolean;
    has_intraday_bar?: boolean; intraday_as_of?: string; intraday_source?: string }
  quote?: LiveQuoteTick
  missing: string[]
}

export type ExecutionMode = 'NOTIFY_ONLY' | 'PAPER_AUTO'
type ActiveStatus = 'ACTIVE' | 'PAUSED'
export type MonitorRuleType = 'PRICE_BELOW' | 'PRICE_ABOVE' | 'CHANGE_PCT_BELOW' | 'CHANGE_PCT_ABOVE' | 'TRAILING_TAKE_PROFIT'

export interface MonitorRuleInput {
  symbol: string
  rule_type: MonitorRuleType
  threshold: number
  action_side: 'BUY' | 'SELL' | 'ALERT'
  quantity: number
  execution_mode: ExecutionMode
  note: string
}

type MonitorRulePatch = Partial<Pick<MonitorRuleInput, 'threshold' | 'quantity' | 'execution_mode' | 'note'> & {
  one_shot: boolean
  status: ActiveStatus
}>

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
  rule_id?: number | null
  alert_type?: string
  symbol: string
  name: string
  severity: 'SUCCESS' | 'BLOCK' | 'WARN' | 'INFO'
  trigger_price: number
  change_pct: number
  message: string
  is_read: boolean
  created_at: string
}

export interface MarketSectorMover {
  name: string
  change_pct: number
  leader?: string
  leader_pct?: number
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
  top_sectors: MarketSectorMover[]
  bottom_sectors?: MarketSectorMover[]
}

export interface MarketOverviewIndex {
  code: string
  symbol: string
  name: string
  price: number
  prev_close?: number | null
  open?: number | null
  high?: number | null
  low?: number | null
  volume?: number | null
  amount?: number | null
  change: number | null
  change_pct: number | null
  date?: string | null
  as_of?: string | null
  is_trading_time?: boolean
  source?: string
}

export interface MarketOverviewResponse {
  session: { status: string; label: string }
  indices: MarketOverviewIndex[]
  total_turnover_yuan: number | null
  as_of: string | null
  source: string | null
  radar: MarketRadar | null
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

export type EvidenceStatus = 'OK' | 'STALE' | 'ERROR' | 'PARTIAL' | 'RATE_LIMITED' | 'UNSUPPORTED'

export interface RiskEvidence {
  exchange: string
  symbol: string
  domain: 'DISCLOSURE' | 'REDUCTION' | 'UNLOCK' | 'FINANCIAL' | 'FUND_FLOW'
  window_start: string
  window_end: string
  fetch_id: number | null
  fetched_at: string | null
  as_of: string | null
  status: EvidenceStatus
  completeness: 'COMPLETE' | 'PARTIAL' | 'UNKNOWN'
  detail: string
  evidence_refs: number[]
  events: {
    id: number
    fetch_id: number
    event_date: string
    title: string
    source: string
    source_url: string | null
    details: Record<string, unknown>
  }[]
  verdict: string
}

export interface GuardianAccount {
  id: number
  name: string
  mode: 'MANUAL_TRACK' | 'QMT_SIM' | 'QMT_LIVE' | 'PAPER'
  broker_account_ref?: string | null
  source: string
  revision: number
  as_of: string | null
  coverage: 'FULL' | 'PARTIAL'
  cash: string | null
}

interface GuardianHoldingRecord {
  id: number
  account_id: number
  exchange: string
  symbol: string
  name: string
  quantity: number | null
  sellable: number | null
  avg_cost: string | null
  stop_loss_price: string | null
  take_profit_price: string | null
  notes: string
}

type GuardianHoldingMutation = GuardianHoldingRecord & { revision: number }

export interface GuardianHolding extends GuardianHoldingRecord {
  current_price: number | null
  current_change_pct: number | null
  market_value: number | null
  pnl?: number | null
  pnl_pct?: number | null
  today_pnl?: number | null
  risk: RiskEvidence[]
  quote_status: EvidenceStatus
  quote_as_of: string | null
  quote: { price: number | null; change_pct: number | null; status: EvidenceStatus; as_of: string | null }
}

export interface GuardianHoldingEdit {
  base_revision?: number
  quantity?: number | null
  sellable?: number | null
  avg_cost?: string | number | null
  stop_loss_price?: string | number | null
  take_profit_price?: string | number | null
  name?: string
  notes?: string
}

export interface GuardianHoldingInput extends GuardianHoldingEdit {
  symbol: string
  exchange?: string
  quantity: number | null
}

export interface GuardianOverview {
  account: GuardianAccount | null
  holdings: GuardianHolding[]
  summary?: GuardianTodayResponse['summary']
  latest_briefing: (DailyBriefing & { summary_json: string }) | null
  pending_import_batches_count: number
  monitor_host: { heartbeat: string | null; status: 'OK' | 'STALE' | 'ERROR' }
  data_health: {
    quotes: Partial<Record<EvidenceStatus, number>>
    risk: Partial<Record<EvidenceStatus, number>>
    risk_coverage_gaps: number
  }
}

export interface GuardianTodayHolding extends GuardianHolding {
  risk: (RiskEvidence & { is_unscanned: boolean; has_events: boolean })[]
  today_pnl: number | null
  pnl: number | null
  pnl_pct: number | null
}

interface GuardianCoverageDomain {
  exchange: string
  symbol: string
  domain: RiskEvidence['domain']
  status: EvidenceStatus
}

export interface TodayEventItem {
  type: 'RISK_EVENT' | 'MONITOR_ALERT'
  id: number
  item_key: string
  symbol: string
  title: string
  occurred_at: string
  exchange?: string
  domain?: RiskEvidence['domain']
  source?: string
  source_url?: string | null
}

export interface GuardianTodayResponse extends Pick<GuardianOverview, 'account' | 'latest_briefing' | 'monitor_host' | 'pending_import_batches_count'> {
  session_phase: 'PRE_MARKET' | 'INTRADAY' | 'POST_CLOSE' | 'CLOSED'
  summary: {
    holdings_count: number
    total_market_value: number | null
    total_cost: number | null
    total_pnl: number | null
    total_pnl_pct: number | null
    today_pnl: number | null
    cash: number | null
    total_assets: number | null
    quote_as_of: string | null
  }
  holdings: GuardianTodayHolding[]
  events: TodayEventItem[]
  dismissed_count: number
  coverage_gaps: {
    unscanned_symbols: string[]
    failed_domains: GuardianCoverageDomain[]
    stale_domains: GuardianCoverageDomain[]
    partial_domains: GuardianCoverageDomain[]
    total_unscanned: number
    total_failed: number
    unscanned_count: number
    fetch_error_count: number
  }
  execution_alert: { is_halted: boolean; unresolved_unknown_count: number; halt_reason: string | null }
}

type HoldingImportSource = 'CSV' | 'EXCEL' | 'TEXT' | 'SCREENSHOT_OCR'

type HoldingImportInput = {
  account_id: number
  coverage?: 'FULL' | 'PARTIAL'
  captured_at?: string
  filename?: string
} & ({ source_kind: 'TEXT'; text: string } | { source_kind: 'SCREENSHOT_OCR'; image_base64: string })

export type HoldingImportResolution = 'APPLY' | 'SKIP'
export type HoldingImportAction = 'ADD' | 'UPDATE' | 'UNCHANGED' | 'INVALID_SKIP' | 'DUPLICATE_SKIP' | 'KEEP_MISSING'

export interface HoldingImportRow {
  id: number
  row_number: number
  action: HoldingImportAction
  raw: Record<string, unknown>
  normalized: {
    exchange?: string
    symbol?: string
    name?: string
    quantity?: number
    sellable?: number
    avg_cost?: string
    stop_loss_price?: string
    take_profit_price?: string
    trade_date?: string
    trade_time?: string | null
    side?: 'BUY' | 'SELL'
    price?: string
    amount?: string | null
  }
  warnings: string[]
  resolution: HoldingImportResolution | null
}

export interface HoldingImportPreview {
  batch_id: number
  account_id: number
  base_revision: number
  source_kind: HoldingImportSource
  file_hash: string
  kind: 'HOLDING' | 'TRADE'
  coverage: 'FULL' | 'PARTIAL'
  captured_at: string
  status: 'PREVIEWED'
  warnings: string[]
  rows: HoldingImportRow[]
}

interface HoldingImportConfirmation {
  batch_id: number
  account_id: number
  status: 'CONFIRMED'
  kind: 'HOLDING' | 'TRADE'
  coverage: 'FULL' | 'PARTIAL'
  revision: number
  actions: Partial<Record<HoldingImportAction, number>>
  applied: number
  trade_records_inserted: number
}

export interface GuardianManualTrade {
  id: number
  account_id: number
  batch_id: number
  trade_date: string
  trade_time: string | null
  exchange: string
  symbol: string
  name: string
  broker_trade_id: string
  side: 'BUY' | 'SELL'
  quantity: number
  price: string
  amount: string | null
  commission: string | null
  stamp_duty: string | null
  transfer_fee: string | null
  fees: string | null
}

export type GuardianFillPeriod = 'today' | 'week' | 'all'

export interface GuardianFillRecord {
  id: string
  record_id: number
  account_id: number
  batch_id: number | null
  trade_date: string
  trade_time: string | null
  exchange: string
  symbol: string
  name: string
  broker_trade_id: string
  side: 'BUY' | 'SELL'
  quantity: number
  price: string
  source_kind: 'MANUAL' | 'BROKER' | 'EXTERNAL' | 'DUAL_VERIFIED'
  source_label: string
}

export interface ArmConditionInput {
  account_id: number
  symbol: string
  name?: string
  rule_kind: 'HARD_STOP_LOSS' | 'TRAILING_TAKE_PROFIT'
  side?: 'SELL'
  trigger_price?: number | string | null
  trailing_pct?: number | string | null
  quantity_cap: number
  min_price_floor?: number | string | null
  expires_at: string
  armed_by?: string
  source?: 'HUMAN' | 'USER' | 'HUMAN_CONFIRM'
}

export interface ArmedCondition {
  id: number
  account_id: number
  symbol: string
  name: string
  rule_kind: ArmConditionInput['rule_kind']
  side: 'SELL'
  trigger_price: string | null
  trailing_pct: string | null
  high_watermark: string | null
  quantity_cap: number
  min_price_floor: string | null
  grant_hash: string
  armed_by: string
  armed_at: string
  expires_at: string
  status: 'ARMED' | 'PAUSED' | 'TRIGGERED' | 'EXPIRED' | 'REVOKED'
  pause_reason: string | null
  last_evaluated_at: string | null
  last_price: string | null
  created_at: string
  updated_at: string
}

export interface ExecutionHalt {
  id: number
  account_id: number | null
  is_halted: boolean
  reason: string
  triggered_by: string
  triggered_at: string
  resumed_by: string | null
  resumed_at: string | null
  updated_at: string
}

export interface ExecutionStatus {
  is_halted: boolean
  halts: ExecutionHalt[]
  unresolved_unknown_count: number
  live_risk_limits: {
    max_order_notional: number
    max_daily_notional: number
    max_daily_orders: number
    max_single_position_pct: number
    max_total_position_pct: number
    max_daily_drawdown_pct: number
    fee_slippage_pct: number
    min_fee_buffer: number
  }
}

interface OrderIntentInput {
  account_id: number
  symbol: string
  name?: string
  side: 'BUY' | 'SELL'
  price: string | number
  quantity: number
  order_type?: 'LIMIT'
  source?: string
  account_revision?: number
}

type OrderIntentConfirm = Partial<Pick<OrderIntentInput, 'account_id' | 'account_revision' | 'symbol' | 'side' | 'price' | 'quantity'>> & {
  confirmation_token: string
}

export interface OrderIntent extends Required<OrderIntentInput> {
  id: number
  price: string
  status: 'DRAFT' | 'AUTHORIZED' | 'RESERVED' | 'DISPATCHING' | 'ACKNOWLEDGED' | 'PART_FILLED' | 'FILLED' | 'CANCEL_PENDING' | 'CANCELED' | 'REJECTED' | 'BLOCKED' | 'UNKNOWN'
  condition_id: number | null
  grant_hash: string | null
  client_order_token: string
  broker_order_id: string | null
  reserved_cash: string
  reserved_qty: number
  risk_checks_json: RiskCheckItem[]
  error_message: string | null
  created_at: string
  updated_at: string
  expires_at: string
}

interface CreatedOrderIntent extends OrderIntent {
  confirmation_token: string | null
  risk: { risk_passed: boolean; risk_level: 'PASS' | 'BLOCK'; checks: RiskCheckItem[] }
}

export interface LlmTestOverrides {
  llm_base_url?: string
  llm_api_key?: string
  llm_fast_model?: string
  llm_reasoning_model?: string
}

export interface DeploymentInput {
  strategy_id: 'dual_ma' | 'macd_volume' | 'boll_reversion' | 'rsi_trend' | 'rsi_mean_reversion' | 'volume_breakout'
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

interface JournalScope {
  account_id?: number
  symbol?: string
}

interface JournalReviewInput extends JournalScope {
  text?: string
  auto_save?: boolean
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

export class ApiError extends Error {
  constructor(public readonly status: number, public readonly detail?: unknown) {
    const message = typeof detail === 'string' ? detail
      : detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string' ? detail.message
      : detail != null ? JSON.stringify(detail) : `请求失败 (${status})`
    super(message)
    this.name = 'ApiError'
  }
}

async function readErrorDetail(res: Response): Promise<unknown> {
  try {
    return (await res.json()).detail
  } catch {
    return undefined
  }
}

async function requestError(res: Response): Promise<ApiError> {
  return new ApiError(res.status, await readErrorDetail(res))
}

const tokenHeader = 'X-MakeMoney-Token'
const mutatingMethods = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])
let sessionToken: string | undefined
let tokenRequest: Promise<string> | undefined

function getLocalToken(): Promise<string> {
  if (sessionToken) return Promise.resolve(sessionToken)
  tokenRequest ??= fetch('/api/runtime/bootstrap', { cache: 'no-store' })
    .then(async (res) => {
      if (!res.ok) throw await requestError(res)
      const { session_token } = await res.json()
      if (typeof session_token !== 'string' || !session_token) {
        throw new Error('本机服务未返回会话令牌')
      }
      sessionToken = session_token
      return session_token
    })
    .finally(() => { tokenRequest = undefined })
  return tokenRequest
}

async function localFetch(path: string, init?: RequestInit): Promise<Response> {
  const headers = new Headers(init?.headers)
  if (!headers.has('Content-Type') && !(init?.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }
  const requestInit = { ...init, headers }
  if (!mutatingMethods.has(init?.method?.toUpperCase() ?? 'GET')) return fetch(path, requestInit)

  const token = await getLocalToken()
  headers.set(tokenHeader, token)
  const response = await fetch(path, requestInit)
  // Only replay a request the backend rejected before entering its write handler.
  if (response.status !== 403 || await readErrorDetail(response.clone()) !== 'Invalid or missing local session token') {
    return response
  }
  if (sessionToken === token) sessionToken = undefined
  headers.set(tokenHeader, await getLocalToken())
  return fetch(path, requestInit)
}

function cloudFetch(path: string, init?: RequestInit): Promise<Response> {
  const endpoint = path.split('?')[0]
  const method = init?.method ?? 'GET'
  const allowed = method === 'GET'
    ? /^(?:\/health|\/api\/market\/(?:overview|radar|indices\/[^/]+\/intraday)|\/api\/stocks\/(?:lookup|search|quotes\/live|[^/]+\/(?:profile|chart|intraday|overview))|\/api\/strategies\/templates)$/.test(endpoint)
    : method === 'POST' && /^(?:\/api\/strategies\/backtest|\/api\/cloud\/(?:llm\/(?:test|models|analyze)|team\/chat))$/.test(endpoint)
  if (!allowed) return Promise.reject(new ApiError(400, '该接口仅适用于本地部署。'))
  if (endpoint.startsWith('/api/cloud/') && window.location.protocol !== 'https:') {
    return Promise.reject(new ApiError(400, '云端模型接口需要 HTTPS 连接。'))
  }
  return fetch(path, { ...init, cache: 'no-store', credentials: 'omit', redirect: 'error',
    headers: { 'Content-Type': 'application/json' } })
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await (isCloudMode ? cloudFetch(path, init) : localFetch(path, init))
  if (!res.ok) throw await requestError(res)
  return res.json()
}

export function cloudPost<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  if (!isCloudMode) return Promise.reject(new ApiError(400, '该接口仅适用于云端模式。'))
  return request<T>(path, { method: 'POST', body: JSON.stringify(body), signal })
}

export const testCloudLlm = (target: CloudLlmTarget) =>
  cloudPost<{ ok: boolean; model: string; reply: string }>('/api/cloud/llm/test', target)

export const fetchCloudLlmModels = (target: CloudLlmTarget) =>
  cloudPost<{ source: string; models: string[] }>('/api/cloud/llm/models', target)

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) search.set(key, String(value))
  }
  return search.size ? `?${search}` : ''
}

export async function streamTeamChat(
  sessionId: number,
  message: string,
  onEvent: (event: string, data: any) => void,
  signal?: AbortSignal,
  options?: TeamChatOptions,
): Promise<void> {
  const res = isCloudMode ? await (async () => {
    const llm_config = buildCloudLlmPayload()
    if (!llm_config.default_target) throw new ApiError(400, '请先配置你的大模型 API Key。')
    const context = await beginCloudChat(sessionId, message, options, signal)
    return cloudFetch('/api/cloud/team/chat', { method: 'POST', signal,
      body: JSON.stringify({ session_id: sessionId, message, ...context, llm_config, options }) })
  })() : await localFetch(`/api/team/sessions/${sessionId}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, ...options }),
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
    if (!data.length) return
    const value = JSON.parse(data.join('\n'))
    if (isCloudMode && (event === 'message' || event === 'artifact')) {
      return saveCloudChatEvent(sessionId, event, value).then(() => onEvent(event, value))
    }
    onEvent(event, value)
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let boundary = /\r?\n\r?\n/.exec(buffer)
      while (boundary) {
        const saved = dispatch(buffer.slice(0, boundary.index))
        if (saved) await saved
        buffer = buffer.slice(boundary.index + boundary[0].length)
        boundary = /\r?\n\r?\n/.exec(buffer)
      }
    }
    buffer += decoder.decode()
    if (buffer.trim()) {
      const saved = dispatch(buffer)
      if (saved) await saved
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

const localApi = {
  confirmResearchAction: (sessionId: number, artifactId: number, input?: Record<string, unknown>) =>
    request<{ rule_id?: number; holding_id?: number; account_id?: number; message?: string }>(
      `/api/team/sessions/${sessionId}/research/${artifactId}/confirm`,
      { method: 'POST', body: JSON.stringify(input ?? {}) },
    ),
  getHealth: (signal?: AbortSignal) => request<{ status: string; service: string }>('/health', { signal }),
  getDashboard: () => request<DashboardData>('/api/dashboard'),
  runDailyAnalysis: () => request<any>('/api/scheduler/run-daily', { method: 'POST' }),

  getMonitorStatus: (signal?: AbortSignal) => request<MonitorStatus>('/api/monitor/status', { signal }),
  listMonitorRules: () => request<MonitorRule[]>('/api/monitor/rules'),
  createMonitorRule: (payload: MonitorRuleInput) =>
    request<MonitorRule>('/api/monitor/rules', { method: 'POST', body: JSON.stringify(payload) }),
  updateMonitorRule: (id: number, payload: MonitorRulePatch) =>
    request<MonitorRule>(`/api/monitor/rules/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  setMonitorRuleStatus: (id: number, status: ActiveStatus) =>
    request<MonitorRule>(`/api/monitor/rules/${id}`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  deleteMonitorRule: (id: number) => request<{ ok: boolean }>(`/api/monitor/rules/${id}`, { method: 'DELETE' }),
  scanMonitorNow: (remindersOnly = false) => request<
    { skipped: false; checked_rules: number; triggered_rules: number; anomalies: number } |
    { skipped: true; reason: string }
  >(`/api/monitor/scan-now${remindersOnly ? '?reminders_only=true' : ''}`, { method: 'POST' }),
  listMonitorAlerts: () => request<MonitorAlert[]>('/api/monitor/alerts'),
  markMonitorAlertsRead: () => request<{ ok: boolean }>('/api/monitor/alerts/read-all', { method: 'POST' }),

  getMarketRadar: (signal?: AbortSignal) => request<MarketRadar>('/api/market/radar', { signal }),
  getMarketOverview: (includeRadar = true, signal?: AbortSignal) =>
    request<MarketOverviewResponse>(`/api/market/overview${query({ include_radar: includeRadar ? 'true' : 'false' })}`, { signal, cache: 'no-store' }),
  getIndexIntraday: (code: string, span: IntradayChartResponse['span'] = '1d', signal?: AbortSignal) =>
    request<IndexIntradayResponse>(`/api/market/indices/${encodeURIComponent(code)}/intraday${query({ span })}`, { signal, cache: 'no-store' }),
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

  getGuardianAccounts: (signal?: AbortSignal) => request<GuardianAccount[]>('/api/guardian/accounts', { signal }),
  createGuardianAccount: (payload: { name: string; mode?: 'MANUAL_TRACK' | 'QMT_SIM' | 'QMT_LIVE'; broker_account_ref?: string; cash?: number }) =>
    request<GuardianAccount>('/api/guardian/accounts', { method: 'POST', body: JSON.stringify(payload) }),
  getGuardianOverview: (accountId?: number, signal?: AbortSignal) =>
    request<GuardianOverview>(`/api/guardian/overview${query({ account_id: accountId })}`, { signal }),
  getGuardianToday: (accountId?: number, signal?: AbortSignal) =>
    request<GuardianTodayResponse>(`/api/guardian/today${query({ account_id: accountId })}`, { signal }),
  ackTodayItem: (payload: { account_id?: number; item_key: string; action: 'ACK' | 'SNOOZE_CLOSE' | 'UNACK' }) =>
    request<{ ok: boolean }>('/api/guardian/today/items/ack', { method: 'POST', body: JSON.stringify(payload) }),
  upsertGuardianHolding: (accountId: number, payload: GuardianHoldingInput) =>
    request<GuardianHoldingMutation>(`/api/guardian/accounts/${accountId}/holdings`, {
      method: 'POST', body: JSON.stringify(payload),
    }),
  patchGuardianHolding: (accountId: number, holdingId: number, payload: GuardianHoldingEdit) =>
    request<GuardianHoldingMutation>(`/api/guardian/accounts/${accountId}/holdings/${holdingId}`, {
      method: 'PATCH', body: JSON.stringify(payload),
    }),
  deleteGuardianHolding: (accountId: number, holdingId: number, baseRevision?: number) =>
    request<{ ok: true; revision: number }>(
      `/api/guardian/accounts/${accountId}/holdings/${holdingId}${query({ base_revision: baseRevision })}`,
      { method: 'DELETE' },
    ),
  runGuardianRiskScan: (accountId: number) =>
    request<{ account_id: number; scans: RiskEvidence[] }>('/api/guardian/risk-scan', {
      method: 'POST', body: JSON.stringify({ account_id: accountId }),
    }),
  getStockRiskEvidence: (symbol: string, signal?: AbortSignal) =>
    request<{ items: RiskEvidence[] }>(`/api/guardian/stocks/${encodeURIComponent(symbol)}/risk`, { signal }),
  scanStockRiskEvidence: (symbol: string) =>
    request<{ items: RiskEvidence[] }>(`/api/guardian/stocks/${encodeURIComponent(symbol)}/risk`, { method: 'POST' }),
  previewHoldingImport: (payload: HoldingImportInput | FormData) =>
    request<HoldingImportPreview>('/api/holding-imports/preview', {
      method: 'POST', body: payload instanceof FormData ? payload : JSON.stringify(payload),
    }),
  confirmHoldingImport: (batchId: number, resolutions: Record<number, HoldingImportResolution>) =>
    request<HoldingImportConfirmation>(`/api/holding-imports/${batchId}/confirm`, {
      method: 'POST', body: JSON.stringify({ resolutions }),
    }),
  listGuardianManualTrades: (accountId: number, signal?: AbortSignal) =>
    request<GuardianManualTrade[]>(`/api/guardian/accounts/${accountId}/manual-trades`, { signal }),
  getGuardianFills: (accountId: number, params?: { period?: GuardianFillPeriod; symbol?: string }, signal?: AbortSignal) =>
    request<GuardianFillRecord[]>(`/api/guardian/accounts/${accountId}/fills${query({ ...params })}`, { signal }),

  getExecutionStatus: (accountId?: number, signal?: AbortSignal) =>
    request<ExecutionStatus>(`/api/execution/status${query({ account_id: accountId })}`, { signal }),
  listOrderIntents: (accountId?: number, signal?: AbortSignal) =>
    request<OrderIntent[]>(`/api/execution/intents${query({ account_id: accountId })}`, { signal }),
  createOrderIntent: (payload: OrderIntentInput) =>
    request<CreatedOrderIntent>('/api/execution/intents', { method: 'POST', body: JSON.stringify(payload) }),
  confirmOrderIntent: (intentId: number, payload: OrderIntentConfirm) =>
    request<OrderIntent>(`/api/execution/intents/${intentId}/confirm`, {
      method: 'POST', body: JSON.stringify(payload),
    }),
  haltExecution: (payload: { account_id?: number; reason: string; triggered_by?: string }) =>
    request<ExecutionHalt>('/api/execution/halt', { method: 'POST', body: JSON.stringify(payload) }),
  resumeExecution: (payload: { account_id?: number; resumed_by?: string; acknowledge_unresolved?: boolean }) =>
    request<ExecutionHalt>('/api/execution/halt/resume', { method: 'POST', body: JSON.stringify(payload) }),
  cancelOpenOrders: (payload: { account_id: number; confirm_cancel: boolean }) =>
    request<{ requested: string[]; failed: { broker_order_id: string; error: string }[] }>(
      '/api/execution/cancel-open-orders', { method: 'POST', body: JSON.stringify(payload) },
    ),
  listArmedConditions: (accountId?: number, signal?: AbortSignal) =>
    request<ArmedCondition[]>(`/api/conditions${query({ account_id: accountId })}`, { signal }),
  armCondition: (payload: ArmConditionInput, conditionId?: number) =>
    request<ArmedCondition>(conditionId === undefined ? '/api/conditions' : `/api/conditions/${conditionId}/arm`, {
      method: 'POST', body: JSON.stringify(payload),
    }),
  revokeCondition: (conditionId: number) =>
    request<ArmedCondition>(`/api/conditions/${conditionId}/revoke`, { method: 'POST' }),
  resumeCondition: (conditionId: number) =>
    request<ArmedCondition>(`/api/conditions/${conditionId}/resume`, { method: 'POST' }),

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

  listJournal: (signal?: AbortSignal, scope?: JournalScope) =>
    request<JournalMemory[]>(`/api/journal${query({ ...scope })}`, { signal }),
  createJournalMemory: (payload: JournalInput & JournalScope & { source?: JournalMemory['source'] }) =>
    request<JournalMemory>('/api/journal', { method: 'POST', body: JSON.stringify(payload) }),
  deleteJournalMemory: (id: number, accountId?: number) =>
    request<{ ok: boolean }>(`/api/journal/${id}${query({ account_id: accountId })}`, { method: 'DELETE' }),
  reviewJournal: (payload: JournalReviewInput = { auto_save: true }) =>
    request<{ review: string; model_used: string; memory: JournalMemory | null }>(
      '/api/journal/ai-review', { method: 'POST', body: JSON.stringify(payload) },
  ),


  getAgentTeamsStatus: (signal?: AbortSignal) => request<AgentTeamsStatus>('/api/agentteams/status', { signal }),
  saveAgentTeamsProvider: (payload: AgentTeamsProviderInput) =>
    request<{ ok: boolean; name: string; verification?: AgentTeamsVerification }>('/api/agentteams/providers', {
      method: 'POST', body: JSON.stringify(payload),
    }),
  verifyAgentTeamsProvider: (name: string, model: string) =>
    request<AgentTeamsVerification>(`/api/agentteams/providers/${encodeURIComponent(name)}/verify`, {
      method: 'POST', body: JSON.stringify({ model }),
    }),
  updateAgentTeamsAgent: (kind: 'manager' | 'worker', name: string, patch: AgentTeamsAgentPatch) =>
    request<{ ok: boolean; name: string }>(`/api/agentteams/agents/${kind}/${encodeURIComponent(name)}`, {
      method: 'PATCH', body: JSON.stringify(patch),
    }),
  createAgentTeamsWorker: (payload: AgentTeamsWorkerInput) =>
    request<{ ok: boolean; name: string; notes: string[] }>('/api/agentteams/workers', {
      method: 'POST', body: JSON.stringify(payload),
    }),

  getTeamRoster: (signal?: AbortSignal) => request<TeamRosterResponse>('/api/team/roster', { signal }),
  listTeamSessions: (signal?: AbortSignal) => request<TeamSession[]>('/api/team/sessions', { signal }),
  createTeamSession: (title?: string, signal?: AbortSignal) =>
    request<TeamSession>('/api/team/sessions', { method: 'POST', body: JSON.stringify({ title }), signal }),
  deleteTeamSession: (id: number, signal?: AbortSignal) =>
    request<{ deleted: boolean }>(`/api/team/sessions/${id}`, { method: 'DELETE', signal }),
  getTeamSession: (id: number, signal?: AbortSignal) =>
    request<TeamSessionDetail>(`/api/team/sessions/${id}`, { signal }),
  streamTeamChat,

  lookupStocks: (q: string, signal?: AbortSignal) =>
    request<{ items: QuickStock[]; partial: boolean }>(`/api/stocks/lookup${query({ q })}`, { signal }),
  getQuickStockProfile: (symbol: string, signal?: AbortSignal) =>
    request<QuickStockProfileData>(`/api/stocks/${encodeURIComponent(symbol)}/profile`, { signal }),
  searchStocks: (q: string, signal?: AbortSignal) =>
    request<{ items: any[] }>(`/api/stocks/search${query({ q })}`, { signal }),
  getWatchlist: (signal?: AbortSignal) => request<{ items: WatchlistItem[] }>('/api/watchlist', { signal }),
  addWatchlist: (payload: { symbol: string; name?: string; industry?: string }) =>
    request<any>('/api/watchlist', { method: 'POST', body: JSON.stringify(payload) }),
  removeWatchlist: (symbol: string) =>
    request<any>(`/api/watchlist/${encodeURIComponent(symbol)}`, { method: 'DELETE' }),

  getStockOverview: (symbol: string, days = 180, signal?: AbortSignal) =>
    request<StockOverview>(`/api/stocks/${encodeURIComponent(symbol)}/overview?days=${days}`, { signal }),
  getQuickStockChart: (symbol: string, days = 60, signal?: AbortSignal) =>
    request<QuickStockChart>(`/api/stocks/${encodeURIComponent(symbol)}/chart${query({ days })}`, { signal }),
  getStockIntraday: (symbol: string, span: IntradayChartResponse['span'] = '1d', signal?: AbortSignal) =>
    request<IntradayChartResponse>(`/api/stocks/${encodeURIComponent(symbol)}/intraday${query({ span })}`, { signal, cache: 'no-store' }),
  getLiveQuotes: (symbols: string[], signal?: AbortSignal) =>
    request<LiveQuotesResponse>(`/api/stocks/quotes/live${query({ symbols: symbols.join(',') })}`, { signal, cache: 'no-store' }),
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
  testLlm: (overrides?: LlmTestOverrides) =>
    request<{ ok: boolean; model: string; reply: string }>('/api/settings/test-llm', {
      method: 'POST', body: overrides === undefined ? undefined : JSON.stringify(overrides),
    }),
  getLlmModels: () => request<{ source: string; models: string[] }>('/api/settings/models'),
}

export const api: typeof localApi & { testCloudLlm: typeof testCloudLlm; fetchCloudLlmModels: typeof fetchCloudLlmModels } = {
  ...localApi,
  ...(isCloudMode ? {
    ...cloudApi,
    getStockOverview: async (symbol: string, days?: number, signal?: AbortSignal) =>
      overlayStockOverview(await localApi.getStockOverview(symbol, days, signal)),
  } : {}),
  testCloudLlm,
  fetchCloudLlmModels,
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
