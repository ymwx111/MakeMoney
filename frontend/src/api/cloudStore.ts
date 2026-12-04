import { ApiError, api, cloudPost } from './client'
import type {
  AnalysisReport, GuardianAccount, GuardianHoldingRecord, GuardianHoldingEdit, GuardianHoldingInput,
  GuardianOverview, GuardianTodayResponse, HoldingImportInput, HoldingImportPreview, HoldingImportResolution,
  HoldingImportRow, HoldingImportConfirmation, LiveQuoteTick, MonitorAlert, MonitorRule, MonitorRuleInput,
  MonitorRulePatch, RiskEvidence, TeamSessionDetail, TeamMessage, TeamArtifact, TeamChatOptions,
  TeamRosterResponse, AgentTeamsStatus, JournalInput, JournalScope, JournalMemory, JournalReviewInput,
  DeploymentInput, DeployedStrategy, ExecutionStatus, StockOverview, TradeProposal, WatchlistItem,
} from './client'
import { buildCloudLlmPayload, CLOUD_ROLE_NAMES, cloudStoragePrefix, isCloudLlmConfigured, readCloudJson } from './cloudLlm'
import { checkPaperTrade, fillPaperTrade, newPaperLedger, paperSummary, type PaperLedger, type PaperTrade } from './cloudPaper'

export * from './cloudLlm'
export const isCloudMode = import.meta.env.VITE_CLOUD_MODE === '1'

type StoredMonitorRule = MonitorRule & { one_shot?: boolean; peak?: number; matched?: boolean; checked_at?: string }
type StoredMemory = JournalMemory & { account_id: number }
type BacktestRun = { id: number; symbol: string; stock_name: string; strategy_id: string; strategy_name: string; ai_diagnosis: string; created_at: string } & Record<string, unknown>
type ProposalInput = Pick<TradeProposal, 'symbol' | 'side' | 'suggested_price' | 'suggested_quantity'>
  & Partial<Pick<TradeProposal, 'name' | 'source' | 'stop_loss_price' | 'take_profit_price' | 'confidence' | 'rationale'>>

const storageKey = cloudStoragePrefix + 'workspace'
const settingsDefaults = {
  max_single_position_pct: 0.2, max_total_position_pct: 0.8, max_daily_drawdown_pct: 0.05,
  min_cash_reserve_pct: 0.15, block_st_stocks: true, monitor_enabled: true,
}
type CloudSettings = typeof settingsDefaults
const accountSource = 'MANUAL'

interface Workspace {
  sequence: number
  accounts: GuardianAccount[]
  holdings: GuardianHoldingRecord[]
  watchlist: WatchlistItem[]
  rules: StoredMonitorRule[]
  alerts: MonitorAlert[]
  acknowledgements: Record<string, true | string>
  imports: Record<number, HoldingImportPreview>
  confirmedImports: Record<number, HoldingImportConfirmation>
  chat: TeamSessionDetail[]
  journal: StoredMemory[]
  paper: PaperLedger
  proposals: TradeProposal[]
  runs: BacktestRun[]
  deployments: DeployedStrategy[]
  reports: AnalysisReport[]
  settings: CloudSettings
}

const initialWorkspace = (): Workspace => ({
  sequence: 3,
  accounts: [{ id: 1, name: '我的实盘', mode: 'MANUAL_TRACK', source: accountSource, cash: null, revision: 1, as_of: null, coverage: 'PARTIAL' }],
  holdings: [],
  watchlist: [
    { id: 1, symbol: '600519', name: '贵州茅台', industry: '白酒', group_name: '默认', notes: '' },
    { id: 2, symbol: '300750', name: '宁德时代', industry: '电池', group_name: '默认', notes: '' },
    { id: 3, symbol: '600036', name: '招商银行', industry: '银行', group_name: '默认', notes: '' },
  ],
  rules: [], alerts: [], acknowledgements: {}, imports: {}, confirmedImports: {},
  chat: [], journal: [], paper: newPaperLedger(), proposals: [], runs: [], deployments: [], reports: [], settings: settingsDefaults,
})

function load(): Workspace {
  const initial = initialWorkspace()
  const saved = readCloudJson<Partial<Workspace>>(storageKey, {})
  return { ...initial, ...saved, settings: { ...settingsDefaults, ...saved.settings } }
}

// Commit related changes as one snapshot and serialize read/modify/write across browser tabs.
async function mutate<T>(update: (state: Workspace) => T, signal?: AbortSignal): Promise<T> {
  const commit = async () => {
    signal?.throwIfAborted()
    const state = load()
    const result = update(state)
    localStorage.setItem(storageKey, JSON.stringify(state))
    return result
  }
  return navigator.locks ? navigator.locks.request(storageKey, commit) : commit()
}

const now = () => new Date().toISOString()
const nextId = (state: Workspace) => ++state.sequence
const unavailable = async (): Promise<never> => { throw new ApiError(400, '此功能需要本地部署。云端支持手工账本和模拟交易。') }

function clock() {
  const time = new Date(Date.now() + 8 * 3_600_000)
  const minute = time.getUTCHours() * 60 + time.getUTCMinutes()
  const weekday = time.getUTCDay() > 0 && time.getUTCDay() < 6
  return { date: time.toISOString().slice(0, 10), minute, weekday,
    trading: weekday && ((minute >= 570 && minute < 690) || (minute >= 780 && minute < 900)) }
}

function stockCode(raw: string) {
  const match = /^(?:(?:SH|SZ|BJ)\.?)?(\d{1,6})(?:\.(?:SH|SZ|BJ))?$/i.exec(raw.trim())
  if (!match) throw new ApiError(400, '请输入有效的 A 股代码。')
  const code = match[1].padStart(6, '0')
  if (!/^(?:60[0135]|68[89]|00[0123]|30[01]|[48]\d{2}|92\d)\d{3}$/.test(code)) throw new ApiError(400, '请输入有效的 A 股代码。')
  return code
}

const exchange = (code: string) => /^(?:4|8|92)/.test(code) ? 'BJ' : code.startsWith('6') ? 'SH' : 'SZ'

async function quotesFor(symbols: string[], signal?: AbortSignal): Promise<Record<string, LiveQuoteTick>> {
  const unique = [...new Set(symbols)]
  const batches = await Promise.allSettled(Array.from({ length: Math.ceil(unique.length / 50) }, (_, index) =>
    api.getLiveQuotes(unique.slice(index * 50, index * 50 + 50), signal)))
  signal?.throwIfAborted()
  return Object.assign({}, ...batches.flatMap(batch => batch.status === 'fulfilled' ? [batch.value.quotes] : []))
}

function accountFor(state: Workspace, id?: number) {
  const account = id === undefined ? state.accounts[0] : state.accounts.find(row => row.id === id)
  if (!account) throw new ApiError(404, '账本不存在。')
  return account
}

function checkRevision(account: GuardianAccount, revision?: number) {
  if (revision !== undefined && revision !== account.revision) throw new ApiError(409, '账本已有更新，请刷新后重试。')
}

function updateRevision(account: GuardianAccount) {
  account.as_of = now()
  return ++account.revision
}

function optionalAmount(value: number | string | null) {
  if (value === null || value === '') return null
  if (!Number.isFinite(Number(value)) || Number(value) < 0) throw new ApiError(400, '请输入有效的非负金额。')
  return String(Number(value))
}

function writeHolding(state: Workspace, accountId: number, symbol: string, input: GuardianHoldingEdit, existing?: GuardianHoldingRecord) {
  const holding = existing ?? { id: nextId(state), account_id: accountId, exchange: exchange(symbol), symbol,
    name: state.watchlist.find(item => item.symbol === symbol)?.name ?? symbol, quantity: null, sellable: null,
    avg_cost: null, stop_loss_price: null, take_profit_price: null, notes: '' }
  const { quantity, sellable, name, notes } = input
  if (quantity !== undefined) holding.quantity = quantity
  if (sellable !== undefined) holding.sellable = sellable
  else if (quantity !== undefined) holding.sellable = quantity === null || holding.sellable === null ? null : Math.min(holding.sellable, quantity)
  const validShares = (shares: number | null) => shares === null || (Number.isSafeInteger(shares) && shares >= 0)
  if (!validShares(holding.quantity) || !validShares(holding.sellable)
    || (holding.sellable !== null && holding.quantity !== null && holding.sellable > holding.quantity)) {
    throw new ApiError(400, '持仓和可卖数量必须为有效股数，可卖数量不得超过持仓。')
  }
  if (name?.trim()) holding.name = name.trim()
  if (notes !== undefined) holding.notes = notes
  for (const key of ['avg_cost', 'stop_loss_price', 'take_profit_price'] as const) {
    const value = input[key]
    if (value !== undefined) holding[key] = optionalAmount(value)
  }
  if (!existing) state.holdings.push(holding)
  return holding
}

async function getGuardianAccounts(signal?: AbortSignal) {
  signal?.throwIfAborted()
  return load().accounts
}

async function createGuardianAccount(input: { name: string; mode?: GuardianAccount['mode']; cash?: number; broker_account_ref?: string }) {
  if (input.mode && input.mode !== 'MANUAL_TRACK') return unavailable()
  const name = input.name.trim()
  if (!name) throw new ApiError(400, '请输入账本名称。')
  return mutate(state => {
    const account: GuardianAccount = { id: nextId(state), name, mode: 'MANUAL_TRACK', source: accountSource,
      revision: 1, as_of: now(), coverage: 'PARTIAL', cash: optionalAmount(input.cash ?? null) }
    state.accounts.push(account)
    return account
  })
}

function upsertGuardianHolding(accountId: number, input: GuardianHoldingInput) {
  return mutate(state => {
    const account = accountFor(state, accountId)
    checkRevision(account, input.base_revision)
    const code = stockCode(input.symbol)
    const existing = state.holdings.find(row => row.account_id === accountId && row.symbol === code)
    return { ...writeHolding(state, accountId, code, input, existing), revision: updateRevision(account) }
  })
}

function patchGuardianHolding(accountId: number, id: number, input: GuardianHoldingEdit) {
  return mutate(state => {
    const account = accountFor(state, accountId)
    checkRevision(account, input.base_revision)
    const existing = state.holdings.find(row => row.account_id === accountId && row.id === id)
    if (!existing) throw new ApiError(404, '持仓不存在。')
    return { ...writeHolding(state, accountId, existing.symbol, input, existing), revision: updateRevision(account) }
  })
}

function deleteGuardianHolding(accountId: number, id: number, revision?: number) {
  return mutate(state => {
    const account = accountFor(state, accountId)
    checkRevision(account, revision)
    if (!state.holdings.some(row => row.account_id === accountId && row.id === id)) throw new ApiError(404, '持仓不存在。')
    state.holdings = state.holdings.filter(row => row.account_id !== accountId || row.id !== id)
    return { ok: true as const, revision: updateRevision(account) }
  })
}

const pendingImports = (state: Workspace, accountId: number) =>
  Object.values(state.imports).filter(batch => batch.account_id === accountId && !state.confirmedImports[batch.batch_id]).length

async function previewHoldingImport(input: HoldingImportInput | FormData): Promise<HoldingImportPreview> {
  const form = input instanceof FormData ? input : undefined
  const payload = input instanceof FormData ? undefined : input
  const source_kind = form ? form.get('source_kind') : payload?.source_kind
  const file = form?.get('file')
  if (source_kind !== 'CSV' && source_kind !== 'TEXT') throw new ApiError(400, '云端支持 CSV 和文本导入。请将截图或 Excel 转为 CSV 或粘贴文本。')
  const content = file instanceof File ? await file.text() : payload?.source_kind === 'TEXT' ? payload.text : String(form?.get('text') ?? '')
  if (!content.trim()) throw new ApiError(400, '请提供持仓数据。')
  const account_id = payload?.account_id ?? Number(form?.get('account_id'))
  const coverage = (payload?.coverage ?? form?.get('coverage')) === 'FULL' ? 'FULL' : 'PARTIAL'
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(content))
  const file_hash = Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('')
  return mutate(state => {
    const account = accountFor(state, account_id)
    const batch_id = nextId(state)
    const seen = new Set<string>()
    const rows = content.split(/\r?\n/).flatMap<HoldingImportRow>((line, index) => {
      if (!line.trim()) return []
      const fields = line.trim().split(/[,，;\t]/).map(value => value.trim().replace(/^"(.*)"$/, '$1'))
      const [code, size, cost] = fields.length > 1 ? fields : line.trim().split(/\s+/)
      if (index === 0 && /^(?:symbol|code|股票代码|证券代码|代码)$/i.test(code)) return []
      const row: HoldingImportRow = { id: index + 1, row_number: index + 1, action: 'INVALID_SKIP',
        raw: { line }, normalized: {}, warnings: [], resolution: null }
      try {
        const symbol = stockCode(code)
        const quantity = Number(size)
        if (!size || !Number.isSafeInteger(quantity) || quantity < 0) throw new Error('股数无效。')
        const avg_cost = optionalAmount(cost || null) ?? undefined
        const existing = state.holdings.find(item => item.account_id === account_id && item.symbol === symbol)
        row.normalized = { symbol, exchange: exchange(symbol), quantity, avg_cost, name: existing?.name }
        row.action = seen.has(symbol) ? 'DUPLICATE_SKIP' : !existing ? 'ADD'
          : existing.quantity === quantity && (avg_cost === undefined || existing.avg_cost === avg_cost) ? 'UNCHANGED' : 'UPDATE'
        if (row.action === 'DUPLICATE_SKIP') row.warnings.push('该代码已在前一行出现。')
        seen.add(symbol)
      } catch {
        row.warnings.push('请使用「股票代码 股数 [成本价]」格式。')
      }
      return [row]
    })
    if (coverage === 'FULL') for (const holding of state.holdings) {
      if (holding.account_id !== account_id || seen.has(holding.symbol)) continue
      rows.push({ id: content.length + rows.length + 1, row_number: rows.length + 1, action: 'KEEP_MISSING', raw: {},
        normalized: { symbol: holding.symbol, name: holding.name }, warnings: ['保留已有持仓。'], resolution: null })
    }
    const preview: HoldingImportPreview = { batch_id, account_id, base_revision: account.revision,
      source_kind, file_hash, kind: 'HOLDING', coverage, captured_at: payload?.captured_at ?? now(), status: 'PREVIEWED', warnings: [], rows }
    state.imports[batch_id] = preview
    return preview
  })
}

function confirmHoldingImport(batchId: number, resolutions: Record<number, HoldingImportResolution>): Promise<HoldingImportConfirmation> {
  return mutate(state => {
    if (state.confirmedImports[batchId]) return state.confirmedImports[batchId]
    const batch = state.imports[batchId]
    if (!batch) throw new ApiError(404, '导入预览不存在。')
    const account = accountFor(state, batch.account_id)
    checkRevision(account, batch.base_revision)
    const actions: HoldingImportConfirmation['actions'] = {}
    let applied = 0
    for (const row of batch.rows) {
      actions[row.action] = (actions[row.action] ?? 0) + 1
      const { symbol, ...input } = row.normalized
      if (!symbol || resolutions[row.id] === 'SKIP' || (row.action !== 'ADD' && row.action !== 'UPDATE')) continue
      writeHolding(state, account.id, symbol, input, state.holdings.find(item => item.account_id === account.id && item.symbol === symbol))
      applied += 1
    }
    if (applied) updateRevision(account)
    const result: HoldingImportConfirmation = { batch_id: batchId, account_id: account.id, status: 'CONFIRMED',
      kind: 'HOLDING', coverage: batch.coverage, revision: account.revision, actions, applied, trade_records_inserted: 0 }
    delete state.imports[batchId]
    state.confirmedImports[batchId] = result
    return result
  })
}

const evidenceDomains: RiskEvidence['domain'][] = ['DISCLOSURE', 'REDUCTION', 'UNLOCK', 'FINANCIAL', 'FUND_FLOW']

function unsupportedEvidence(symbol: string): RiskEvidence[] {
  return evidenceDomains.map(domain => ({ exchange: exchange(symbol), symbol, domain, window_start: '', window_end: '',
    fetch_id: null, fetched_at: null, as_of: null, status: 'UNSUPPORTED', completeness: 'UNKNOWN',
    detail: '云端行情服务暂未提供此风险数据。', evidence_refs: [], events: [], verdict: '' }))
}

const sum = (values: (number | null)[]) => values.every((value): value is number => value !== null)
  ? values.reduce((total, value) => total + value, 0) : null

async function getGuardianToday(id?: number, signal?: AbortSignal): Promise<GuardianTodayResponse> {
  const snapshot = load()
  const account = accountFor(snapshot, id)
  const rows = snapshot.holdings.filter(row => row.account_id === account.id)
  const quotes = await quotesFor(rows.map(row => row.symbol), signal)
  const current = clock()
  const holdings = rows.map(row => {
    const tick = quotes[row.symbol]
    const price = tick?.price ?? null
    const change_pct = tick?.change_pct ?? null
    const market_value = price !== null && row.quantity !== null ? price * row.quantity : null
    const cost = row.avg_cost !== null && row.quantity !== null ? Number(row.avg_cost) * row.quantity : null
    const pnl = market_value !== null && cost !== null ? market_value - cost : null
    const move = tick?.prev_close ? tick.price - tick.prev_close : tick?.change
    const status = !tick ? 'ERROR' : tick.date < current.date && current.trading ? 'STALE' : 'OK'
    return { ...row, name: tick?.name || row.name, current_price: price, current_change_pct: change_pct, market_value,
      pnl, pnl_pct: pnl !== null && cost ? pnl / cost * 100 : null,
      today_pnl: row.quantity !== null && move != null && tick.date === current.date ? row.quantity * move : null,
      risk: unsupportedEvidence(row.symbol).map(item => ({ ...item, is_unscanned: true, has_events: false })),
      quote_status: status, quote_as_of: tick?.as_of ?? null, quote: { price, change_pct, status, as_of: tick?.as_of ?? null },
    } satisfies GuardianTodayResponse['holdings'][number]
  })
  const marketValue = sum(holdings.map(row => row.market_value))
  const totalCost = sum(holdings.map(row => row.avg_cost !== null && row.quantity !== null ? Number(row.avg_cost) * row.quantity : null))
  const totalPnl = marketValue !== null && totalCost !== null ? marketValue - totalCost : null
  const cash = account.cash === null ? null : Number(account.cash)
  const events = snapshot.alerts.filter(alert => alert.created_at >= shanghaiDayStart(current.date))
    .map(alert => ({ type: 'MONITOR_ALERT' as const, id: alert.id, item_key: 'alert:' + alert.id,
      symbol: alert.symbol, title: alert.message, occurred_at: alert.created_at }))
  const visible = events.filter(event => {
    const ack = snapshot.acknowledgements[account.id + ':' + event.item_key]
    return ack !== true && (!ack || ack <= now())
  })
  const unscanned_symbols = holdings.map(row => row.symbol)
  return { account, holdings, session_phase: !current.weekday ? 'CLOSED' : current.minute < 570 ? 'PRE_MARKET'
    : current.minute < 900 ? 'INTRADAY' : 'POST_CLOSE',
    summary: { holdings_count: holdings.length, total_market_value: marketValue, total_cost: totalCost,
      total_pnl: totalPnl, total_pnl_pct: totalPnl !== null && totalCost ? totalPnl / totalCost * 100 : null,
      today_pnl: sum(holdings.map(row => row.today_pnl)), cash,
      total_assets: marketValue !== null && cash !== null ? cash + marketValue : null,
      quote_as_of: marketValue !== null ? holdings.map(row => row.quote_as_of).sort()[0] ?? null : null },
    events: visible, dismissed_count: events.length - visible.length, latest_briefing: null,
    pending_import_batches_count: pendingImports(snapshot, account.id), monitor_host: { heartbeat: null, status: 'OK' },
    coverage_gaps: { unscanned_symbols, failed_domains: [], stale_domains: [], partial_domains: [],
      total_unscanned: unscanned_symbols.length, total_failed: 0, unscanned_count: unscanned_symbols.length, fetch_error_count: 0 },
    execution_alert: { is_halted: false, unresolved_unknown_count: 0, halt_reason: null },
  }
}

function shanghaiDayStart(date: string) {
  return new Date(date + 'T00:00:00+08:00').toISOString()
}

async function getGuardianOverview(id?: number, signal?: AbortSignal): Promise<GuardianOverview & { summary: GuardianTodayResponse['summary']; holdings: GuardianTodayResponse['holdings'] }> {
  const { account, holdings, latest_briefing, pending_import_batches_count, monitor_host, summary } = await getGuardianToday(id, signal)
  const quoteCounts: GuardianOverview['data_health']['quotes'] = {}
  for (const row of holdings) quoteCounts[row.quote_status] = (quoteCounts[row.quote_status] ?? 0) + 1
  return { account, holdings, latest_briefing, pending_import_batches_count, monitor_host, summary,
    data_health: { quotes: quoteCounts, risk: { UNSUPPORTED: holdings.length * evidenceDomains.length }, risk_coverage_gaps: holdings.length } }
}

function ackTodayItem(input: { account_id?: number; item_key: string; action: 'ACK' | 'SNOOZE_CLOSE' | 'UNACK' }) {
  return mutate(state => {
    const account = accountFor(state, input.account_id)
    const key = account.id + ':' + input.item_key
    if (input.action === 'UNACK') delete state.acknowledgements[key]
    else if (input.action === 'ACK') state.acknowledgements[key] = true
    else {
      const current = clock()
      if (current.minute < 900 && current.weekday) state.acknowledgements[key] = new Date(current.date + 'T15:00:00+08:00').toISOString()
      else delete state.acknowledgements[key]
    }
    return { ok: true }
  })
}

async function getWatchlist(signal?: AbortSignal) {
  signal?.throwIfAborted()
  return { items: load().watchlist }
}

function addWatchlist(input: { symbol: string; name?: string; industry?: string }) {
  const symbol = stockCode(input.symbol)
  return mutate(state => {
    const existing = state.watchlist.find(item => item.symbol === symbol)
    if (existing) return existing
    const item: WatchlistItem = { id: nextId(state), symbol, name: input.name?.trim() || symbol, industry: input.industry ?? '',
      group_name: '默认', notes: '' }
    state.watchlist.push(item)
    return item
  })
}

function removeWatchlist(rawSymbol: string) {
  const symbol = stockCode(rawSymbol)
  return mutate(state => {
    state.watchlist = state.watchlist.filter(row => row.symbol !== symbol)
    return { ok: true }
  })
}

const monitorInterval = 15

async function getMonitorStatus(signal?: AbortSignal) {
  signal?.throwIfAborted()
  const { rules, alerts } = load()
  return { is_trading_time: clock().trading, interval_seconds: monitorInterval,
    active_rules_count: rules.filter(rule => rule.status === 'ACTIVE').length,
    unread_alerts_count: alerts.filter(alert => !alert.is_read).length }
}

async function listMonitorRules(): Promise<MonitorRule[]> {
  const { rules } = load()
  const quotes = await quotesFor(rules.map(rule => rule.symbol))
  return rules.map(rule => {
    const tick = quotes[rule.symbol]
    const price = tick?.price
    return { ...rule, name: tick?.name || rule.name, current_price: price ?? null, current_change_pct: tick?.change_pct ?? null,
      distance_pct: price && (rule.rule_type === 'PRICE_ABOVE' || rule.rule_type === 'PRICE_BELOW') ? (rule.threshold / price - 1) * 100 : null }
  })
}

function validateRule(rule: MonitorRuleInput) {
  if (!Number.isFinite(rule.threshold) || (rule.rule_type.startsWith('PRICE') && rule.threshold <= 0)
    || (rule.rule_type === 'TRAILING_TAKE_PROFIT' && (rule.threshold <= 0 || rule.threshold >= 100))
    || !Number.isSafeInteger(rule.quantity) || rule.quantity < 0) throw new ApiError(400, '监控阈值或股数无效。')
}

function createMonitorRule(input: MonitorRuleInput) {
  const symbol = stockCode(input.symbol)
  validateRule(input)
  return mutate(state => {
    const name = state.holdings.find(row => row.symbol === symbol)?.name ?? state.watchlist.find(row => row.symbol === symbol)?.name
    const rule: StoredMonitorRule = { ...input, symbol, id: nextId(state), name: name || symbol, status: 'ACTIVE' }
    state.rules.push(rule)
    return rule
  })
}

function updateMonitorRule(id: number, patch: MonitorRulePatch) {
  return mutate(state => {
    const rule = state.rules.find(item => item.id === id)
    if (!rule) throw new ApiError(404, '监控规则不存在。')
    const reset = patch.threshold !== undefined || patch.status === 'ACTIVE'
    Object.assign(rule, patch)
    validateRule(rule)
    if (reset) {
      delete rule.peak
      delete rule.matched
      delete rule.checked_at
    }
    return rule
  })
}

function deleteMonitorRule(id: number) {
  return mutate(state => {
    state.rules = state.rules.filter(rule => rule.id !== id)
    return { ok: true }
  })
}

function matchesRule(rule: StoredMonitorRule, tick: LiveQuoteTick) {
  switch (rule.rule_type) {
    case 'PRICE_ABOVE': return tick.price >= rule.threshold
    case 'PRICE_BELOW': return tick.price <= rule.threshold
    case 'CHANGE_PCT_ABOVE': return tick.change_pct !== null && tick.change_pct >= rule.threshold
    case 'CHANGE_PCT_BELOW': return tick.change_pct !== null && tick.change_pct <= rule.threshold
    case 'TRAILING_TAKE_PROFIT':
      rule.peak = Math.max(rule.peak ?? tick.price, tick.price)
      return (rule.peak - tick.price) / rule.peak * 100 >= rule.threshold
  }
}

function paperSymbols(paper: PaperLedger, currentDate: string) {
  return [...paper.positions.map(row => row.symbol), ...paper.orders.filter(order => order.trade_date === currentDate).map(order => order.symbol)]
}

async function scanMonitorNow(remindersOnly = false, signal?: AbortSignal) {
  const snapshot = load()
  const eligible = (rule: MonitorRule) => rule.status === 'ACTIVE' && (!remindersOnly || rule.execution_mode === 'NOTIFY_ONLY' || rule.action_side === 'ALERT')
  const rules = snapshot.rules.filter(eligible)
  if (!rules.length) return { skipped: true as const, reason: '没有启用的监控规则。' }
  const date = clock().date
  const auto = rules.some(rule => rule.execution_mode === 'PAPER_AUTO' && rule.action_side !== 'ALERT')
  const quotes = await quotesFor([...rules.map(rule => rule.symbol), ...(auto ? paperSymbols(snapshot.paper, date) : [])], signal)
  return mutate(state => {
    let triggered_rules = 0
    let checked_rules = 0
    let anomalies = 0
    for (const rule of state.rules.filter(rule => eligible(rule) && rules.some(original => original.id === rule.id))) {
      const tick = quotes[rule.symbol]
      if (!tick?.price) { anomalies++; continue }
      if (rule.checked_at && tick.as_of <= rule.checked_at) continue
      checked_rules++
      rule.checked_at = tick.as_of
      const previous = rule.matched
      rule.matched = matchesRule(rule, tick)
      if (!rule.matched || previous) continue
      triggered_rules++
      if (rule.one_shot) rule.status = 'TRIGGERED'
      const name = tick.name || rule.name
      let severity: MonitorAlert['severity'] = 'INFO'
      let message = name + '（' + rule.symbol + '）触发监控条件。' + (rule.note ? ' ' + rule.note : '')
      if (rule.execution_mode === 'PAPER_AUTO' && rule.action_side !== 'ALERT' && tick.date === date && tick.is_trading_time && clock().trading) {
        const trade = { symbol: tick.symbol, name, price: tick.price, side: rule.action_side, quantity: rule.quantity, rationale: rule.note }
        const result = executePaper(state, trade, date, quotes)
        severity = result.executed ? 'SUCCESS' : 'BLOCK'
        message += result.executed ? ' 已模拟成交。' : ' 模拟成交受风控限制。'
      }
      state.alerts.unshift({ id: nextId(state), rule_id: rule.id, alert_type: 'MONITOR_RULE', symbol: rule.symbol,
        name, severity, trigger_price: tick.price, change_pct: tick.change_pct ?? 0, message,
        is_read: false, created_at: now() })
    }
    return { skipped: false as const, checked_rules, triggered_rules, anomalies }
  }, signal)
}

function markMonitorAlertsRead() {
  return mutate(state => {
    for (const alert of state.alerts) alert.is_read = true
    return { ok: true }
  })
}

async function getSettings() {
  return load().settings
}

function updateSettings(input: Partial<CloudSettings>) {
  return mutate(state => {
    for (const key of ['max_single_position_pct', 'max_total_position_pct', 'min_cash_reserve_pct', 'max_daily_drawdown_pct'] as const) {
      const value = input[key]
      if (value === undefined) continue
      if (!Number.isFinite(value) || value < 0 || value > 1) throw new ApiError(400, '风控比例必须在 0% 到 100% 之间。')
      state.settings[key] = value
    }
    for (const key of ['block_st_stocks', 'monitor_enabled'] as const) {
      if (typeof input[key] === 'boolean') state.settings[key] = input[key]
    }
    return state.settings
  })
}

async function getExecutionStatus(_id?: number, signal?: AbortSignal): Promise<ExecutionStatus> {
  signal?.throwIfAborted()
  const settings = load().settings
  return { is_halted: false, halts: [], unresolved_unknown_count: 0, live_risk_limits: {
    max_order_notional: 0, max_daily_notional: 0, max_daily_orders: 0, max_single_position_pct: settings.max_single_position_pct,
    max_total_position_pct: settings.max_total_position_pct, max_daily_drawdown_pct: settings.max_daily_drawdown_pct,
    fee_slippage_pct: 0, min_fee_buffer: 0,
  } }
}

function memoriesFor(state: Workspace, scope: JournalScope = {}) {
  const account = accountFor(state, scope.account_id)
  const symbol = scope.symbol ? stockCode(scope.symbol) : undefined
  return state.journal.filter(row => row.account_id === account.id && (symbol === undefined || symbol === row.symbol))
}

async function listJournal(signal?: AbortSignal, scope?: JournalScope) {
  signal?.throwIfAborted()
  return memoriesFor(load(), scope)
}

function createJournalMemory(input: JournalInput & JournalScope & { source?: JournalMemory['source'] }) {
  return mutate(state => {
    const { title, content, category, source } = input
    if (!title.trim() || !content.trim()) throw new ApiError(400, '请填写日志标题和内容。')
    const entry: StoredMemory = { id: nextId(state), account_id: accountFor(state, input.account_id).id,
      symbol: input.symbol ? stockCode(input.symbol) : '', title, content, category, source: source ?? 'USER', created_at: now() }
    state.journal.unshift(entry)
    return entry
  })
}

function deleteJournalMemory(id: number, accountId?: number) {
  return mutate(state => {
    const account = accountFor(state, accountId)
    state.journal = state.journal.filter(row => row.id !== id || row.account_id !== account.id)
    return { ok: true }
  })
}

function analyze<T>(kind: 'journal_review' | 'stock_report' | 'backtest_diagnosis', payload: unknown) {
  const llm = buildCloudLlmPayload()
  const role = kind === 'stock_report' ? 'market-analyst' : kind === 'backtest_diagnosis' ? 'quant-researcher' : 'risk-portfolio-advisor'
  const target = llm.roles[role] ?? llm.default_target
  if (!target) throw new ApiError(400, '请先在系统设置配置大模型 API Key。')
  return cloudPost<T>('/api/cloud/llm/analyze', { kind, payload, llm_target: target })
}

async function reviewJournal(input: JournalReviewInput = { auto_save: true }) {
  const entries = memoriesFor(load(), input)
  const text = (input.text ?? '').slice(0, 40_000)
  const result = isCloudLlmConfigured()
    ? await analyze<{ review: string; model_used: string }>('journal_review', { text,
      memories: entries.slice(0, 12).map(({ category, title, content }) => ({ category, title: title.slice(0, 160), content: content.slice(0, 1_200) })) })
    : { model_used: '本地规则', review: entries.length || text.trim()
      ? ['### 交易复盘', '已记录 ' + entries.length + ' 条日志，其中失误 ' + entries.filter(row => row.category === 'MISTAKE').length + ' 条。',
        '逐笔核对入场依据、仓位上限和退出条件。下一次下单前记录可接受的最大损失与盘面失效信号。'].join('\n\n')
      : '暂无可复盘记录。先记录入场理由、仓位和退出计划。' }
  const memory = input.auto_save ? await createJournalMemory({ account_id: input.account_id, symbol: input.symbol,
    category: 'DISCIPLINE', title: '交易复盘', content: result.review, source: 'AI_REVIEW' }) : null
  return { ...result, memory }
}

function sessionFor(state: Workspace, id: number) {
  const room = state.chat.find(row => row.session.id === id)
  if (!room) throw new ApiError(404, '投研会话不存在。')
  return room
}

async function listTeamSessions(signal?: AbortSignal) {
  signal?.throwIfAborted()
  return load().chat.map(row => row.session).sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.id - a.id)
}

function createTeamSession(title?: string, signal?: AbortSignal) {
  return mutate(state => {
    const session = { id: nextId(state), title: title?.trim() || '新投研会话', created_at: now(), updated_at: now() }
    state.chat.push({ session, messages: [], artifacts: [] })
    return session
  }, signal)
}

async function getTeamSession(id: number, signal?: AbortSignal) {
  signal?.throwIfAborted()
  return sessionFor(load(), id)
}

function deleteTeamSession(id: number, signal?: AbortSignal) {
  return mutate(state => {
    const deleted = state.chat.some(row => row.session.id === id)
    state.chat = state.chat.filter(row => row.session.id !== id)
    return { deleted }
  }, signal)
}

export function beginCloudChat(sessionId: number, message: string, options?: TeamChatOptions, signal?: AbortSignal) {
  return mutate(state => {
    const room = sessionFor(state, sessionId)
    const history = room.messages.slice(-16).map(({ sender_role, content }) => ({ sender_role, content: content.slice(0, 4_000) }))
    const account = options?.account_id === undefined ? undefined : accountFor(state, options.account_id)
    const portfolio_context = {
      watchlist: state.watchlist.slice(0, 100).map(({ symbol, name }) => ({ symbol, name: name.slice(0, 120) })),
      ...(account && { account: { id: account.id, name: account.name.slice(0, 120), cash: account.cash },
        holdings: state.holdings.filter(row => row.account_id === account.id).slice(0, 100)
          .map(({ symbol, name, quantity, avg_cost, notes }) => ({ symbol, name: name.slice(0, 120), quantity, avg_cost, notes: notes.slice(0, 300) })),
        journal: memoriesFor(state, { account_id: account.id }).slice(0, 12)
          .map(({ title, content, category, symbol }) => ({ title: title.slice(0, 120), content: content.slice(0, 1_000), category, symbol })),
      }),
    }
    if (!room.messages.length && room.session.title === '新投研会话') room.session.title = message.trim().replace(/\s+/g, ' ').slice(0, 28) || room.session.title
    const userMessage: TeamMessage = { id: nextId(state), session_id: sessionId,
      sender_role: 'user', sender_name: '用户', content: message, tool_calls: [], cards: [], created_at: now() }
    room.session.updated_at = userMessage.created_at
    room.messages.push(userMessage)
    return { history, portfolio_context }
  }, signal)
}

export function saveCloudChatEvent(sessionId: number, event: 'message' | 'artifact', value: TeamMessage | TeamArtifact) {
  return mutate(state => {
    const room = state.chat.find(item => item.session.id === sessionId)
    if (!room || value.session_id !== sessionId) return
    if (event === 'message') {
      const message = value as TeamMessage
      room.messages = [...room.messages.filter(row => row.id !== message.id), message]
    } else {
      const artifact = value as TeamArtifact
      room.artifacts = [...room.artifacts.filter(row => row.id !== artifact.id), artifact]
    }
    room.session.updated_at = now()
  })
}

async function getTeamRoster(signal?: AbortSignal): Promise<TeamRosterResponse> {
  signal?.throwIfAborted()
  const { default_target, roles } = buildCloudLlmPayload()
  const roster: TeamRosterResponse['roster'] = {}
  for (const [role, name] of Object.entries(CLOUD_ROLE_NAMES)) {
    roster[role] = { name, tier: role === 'manager' || role === 'quant-researcher' ? 'reasoning' : 'fast', aliases: [name], tools: [] }
  }
  return { roster, llm_configured: Boolean(default_target), llm_fast_model: roles['market-analyst']?.model ?? default_target?.model ?? '',
    llm_reasoning_model: roles.manager?.model ?? default_target?.model ?? '' }
}

async function getAgentTeamsStatus(signal?: AbortSignal): Promise<AgentTeamsStatus> {
  signal?.throwIfAborted()
  return { connected: isCloudLlmConfigured(), primary_enabled: true, matrix_ready: false, error: null,
    dashboard_url: '', higress_console_url: '', element_url: '', manager: null, workers: [], providers: [], mcps: [] }
}

async function getTradesOverview() {
  const { paper, proposals } = load()
  const date = clock().date
  return { account: paperSummary(paper, date, await quotesFor(paper.positions.map(row => row.symbol))),
    proposals: proposals.filter(row => row.status === 'PENDING'), orders: paper.orders }
}

function executePaper(state: Workspace, trade: PaperTrade, date: string, quotes: Record<string, LiveQuoteTick>) {
  const checked = checkPaperTrade(state.paper, state.settings, trade, date, quotes)
  if (!checked.risk.risk_passed) return { executed: false as const, risk: checked.risk }
  const order_id = fillPaperTrade(state.paper, trade, checked, date, nextId(state))
  return { executed: true as const, order_id, risk: checked.risk, account: paperSummary(state.paper, date, quotes) }
}

async function directTrade(input: PaperTrade) {
  const trade = { ...input, symbol: stockCode(input.symbol) }
  const date = clock().date
  const quotes = await quotesFor([trade.symbol, ...paperSymbols(load().paper, date)])
  return mutate(state => executePaper(state, trade, clock().date, quotes))
}

function makeProposal(state: Workspace, input: ProposalInput, date: string, quotes: Record<string, LiveQuoteTick>) {
  const checked = checkPaperTrade(state.paper, state.settings, { symbol: input.symbol, name: input.name,
    side: input.side, price: input.suggested_price, quantity: input.suggested_quantity }, date, quotes)
  const proposal: TradeProposal = { id: nextId(state), symbol: input.symbol, name: checked.name, side: input.side,
    source: input.source ?? 'MANUAL', suggested_price: input.suggested_price, suggested_quantity: input.suggested_quantity,
    stop_loss_price: input.stop_loss_price ?? null, take_profit_price: input.take_profit_price ?? null,
    confidence: input.confidence ?? 0, rationale: input.rationale ?? '', risk_passed: checked.risk.risk_passed,
    risk_level: checked.risk.risk_level, risk_checks: checked.risk.checks, status: 'PENDING', human_note: '', created_at: now() }
  state.proposals.unshift(proposal)
  return proposal
}

async function createProposal(input: ProposalInput) {
  const symbol = stockCode(input.symbol)
  const date = clock().date
  const quotes = await quotesFor([symbol, ...paperSymbols(load().paper, date)])
  return mutate(state => makeProposal(state, { ...input, symbol }, date, quotes))
}

function pendingProposal(state: Workspace, id: number) {
  const row = state.proposals.find(item => item.id === id)
  if (!row) throw new ApiError(404, '交易提案不存在。')
  if (row.status !== 'PENDING') throw new ApiError(409, '该提案已处理。')
  return row
}

async function confirmProposal(id: number, input: { price?: number; quantity?: number; note?: string }) {
  const snapshot = load()
  const { symbol } = pendingProposal(snapshot, id)
  const quotes = await quotesFor([symbol, ...paperSymbols(snapshot.paper, clock().date)])
  return mutate(state => {
    const row = pendingProposal(state, id)
    const result = executePaper(state, { symbol, name: row.name, side: row.side,
      price: input.price ?? row.suggested_price, quantity: input.quantity ?? row.suggested_quantity,
      rationale: input.note || row.rationale }, clock().date, quotes)
    if (!result.executed) throw new ApiError(400, result.risk.checks.filter(check => check.status === 'BLOCK').map(check => check.detail).join(' '))
    row.status = 'CONFIRMED'
    row.human_note = input.note ?? ''
    return result
  })
}

function rejectProposal(id: number, reason: string) {
  return mutate(state => {
    const row = pendingProposal(state, id)
    row.status = 'REJECTED'
    row.human_note = reason
    return row
  })
}

async function resetAccount(initial: number) {
  if (!Number.isFinite(initial) || initial <= 0) throw new ApiError(400, '请输入有效的初始本金。')
  return mutate(state => {
    state.paper = newPaperLedger(initial)
    state.proposals = []
    return paperSummary(state.paper, clock().date)
  })
}

interface BacktestRequest {
  symbol: string
  strategy_id: string
  days?: number
  initial_capital?: number
  params?: Record<string, number>
}

async function runBacktest({ symbol, strategy_id, days, initial_capital, params }: BacktestRequest) {
  // Send only the public strategy inputs accepted by the stateless endpoint.
  const result = await cloudPost<BacktestRun>('/api/strategies/backtest', { symbol: stockCode(symbol), strategy_id, days, initial_capital, params })
  return mutate(state => {
    state.runs.unshift(result)
    return result
  })
}

async function diagnoseBacktestRun(id: number) {
  const run = load().runs.find(row => row.id === id)
  if (!run) throw new ApiError(404, '回测记录不存在。')
  const { ai_diagnosis } = await analyze<{ ai_diagnosis: string }>('backtest_diagnosis', run)
  return mutate(state => {
    const current = state.runs.find(row => row.id === id)
    if (!current) throw new ApiError(404, '回测记录不存在。')
    current.ai_diagnosis = ai_diagnosis
    return { id, ai_diagnosis }
  })
}

async function deployStrategy(input: DeploymentInput) {
  const symbol = stockCode(input.symbol)
  if (!Number.isFinite(input.allocated_capital) || input.allocated_capital <= 0) throw new ApiError(400, '请输入有效的跟踪资金。')
  return mutate(state => {
    const deployed: DeployedStrategy = { ...input, symbol, id: nextId(state), strategy_name: input.strategy_name || input.strategy_id,
      status: 'ACTIVE', last_signal: 'HOLD', last_signal_reason: '', last_checked_at: null }
    state.deployments.push(deployed)
    return deployed
  })
}

function setDeployedStrategyStatus(id: number, status: DeployedStrategy['status']) {
  return mutate(state => {
    const row = state.deployments.find(item => item.id === id)
    if (!row) throw new ApiError(404, '跟踪策略不存在。')
    row.status = status
    return row
  })
}

function deleteDeployedStrategy(id: number) {
  return mutate(state => {
    state.deployments = state.deployments.filter(row => row.id !== id)
    return { ok: true }
  })
}

function strategySignal(strategy: DeployedStrategy, bars: Awaited<ReturnType<typeof api.getQuickStockChart>>['bars']) {
  const previous = bars[bars.length - 2]
  const last = bars[bars.length - 1]
  const params = strategy.params
  const hold = { side: 'HOLD', reason: '最新收盘未触发进出场信号。' } as const
  if (!previous || !last) return hold
  if (strategy.strategy_id === 'dual_ma') {
    const fast = params.fast_window ?? 5, slow = params.slow_window ?? 20
    const mean = (values: number[]) => values.reduce((total, value) => total + value, 0) / values.length
    const spread = (end: number) => mean(bars.slice(end - fast, end).map(row => row.close)) - mean(bars.slice(end - slow, end).map(row => row.close))
    if (bars.length <= slow) return hold
    const before = spread(bars.length - 1), after = spread(bars.length)
    if (before <= 0 && after > 0) return { side: 'BUY', reason: '均线金叉' } as const
    if (before >= 0 && after < 0) return { side: 'SELL', reason: '均线死叉' } as const
  } else if (strategy.strategy_id === 'rsi_mean_reversion') {
    let gain = 0, loss = 0, priorRsi = 50, rsi = 50
    for (let i = 1; i < bars.length; i++) {
      const move = bars[i].close - bars[i - 1].close
      const weight = i <= 14 ? 1 : 1 / 14
      const carry = i <= 14 ? 1 : 13 / 14
      gain = gain * carry + Math.max(0, move) * weight
      loss = loss * carry + Math.max(0, -move) * weight
      if (i === 14) { gain /= 14; loss /= 14 }
      priorRsi = rsi
      rsi = loss ? 100 - 100 / (1 + gain / loss) : gain ? 100 : 50
    }
    if (bars.length <= 15) return hold
    const buy = params.rsi_buy ?? 30
    if (priorRsi <= buy && rsi > buy) return { side: 'BUY', reason: 'RSI 超卖反弹' } as const
    if (rsi >= (params.rsi_sell ?? 70)) return { side: 'SELL', reason: 'RSI 达到超买阈值' } as const
  } else if (strategy.strategy_id === 'volume_breakout' && bars.length > 20) {
    const high = Math.max(...bars.slice(-21, -1).map(row => row.high))
    const volume = bars.slice(-6, -1).reduce((total, row) => total + (row.volume ?? 0), 0) / 5
    if (last.close > high && volume > 0 && (last.volume ?? 0) >= volume * (params.vol_ratio_min ?? 1.5)) {
      return { side: 'BUY', reason: '放量突破 20 日高点' } as const
    }
  }
  return hold
}

async function scanDeployedStrategies() {
  const snapshot = load()
  const active = snapshot.deployments.filter(row => row.status === 'ACTIVE')
  const date = clock().date
  const charts = new Map(await Promise.all([...new Set(active.map(row => row.symbol))].map(async symbol =>
    [symbol, await api.getQuickStockChart(symbol, 600).catch(() => null)] as const)))
  const quotes = await quotesFor([...charts.keys(), ...paperSymbols(snapshot.paper, date)])
  return mutate(state => {
    let checked_strategies = 0, proposals_created = 0, orders_executed = 0
    for (const row of state.deployments.filter(item => item.status === 'ACTIVE' && active.some(original => original.id === item.id))) {
      const bars = charts.get(row.symbol)?.bars.filter(bar => !bar.is_intraday) ?? []
      const last = bars[bars.length - 1]
      if (!last) continue
      const previous = row.last_checked_at
      row.last_checked_at = now()
      checked_strategies++
      const signal = strategySignal(row, bars)
      const position = paperSummary(state.paper, date, quotes).positions.find(item => item.symbol === row.symbol)
      const tick = quotes[row.symbol]
      const price = tick?.price ?? last.close
      const change = position ? price / position.avg_cost - 1 : 0
      const previousSignal = row.last_signal
      const exiting = position && (change <= -(row.params.stop_loss_pct ?? 0.08) || change >= (row.params.take_profit_pct ?? 0.25))
      const side = exiting ? 'SELL' : signal.side
      const rationale = exiting ? (change < 0 ? '触发策略止损' : '触发策略止盈') : signal.reason
      row.last_signal = side
      row.last_signal_reason = rationale
      if (side === 'HOLD' || (previous && previous >= shanghaiDayStart(last.date) && previousSignal === side)) continue
      const increment = /^(?:68|4|8|92)/.test(row.symbol) ? 1 : 100
      const quantity = side === 'SELL' ? position?.available_quantity ?? 0 : Math.floor(row.allocated_capital / (price * increment)) * increment
      if (quantity < (side === 'SELL' ? 1 : row.symbol.startsWith('68') ? 200 : 100)) continue
      const trade = { symbol: row.symbol, name: row.stock_name, side, price, quantity, rationale }
      if (row.execution_mode === 'PAPER_AUTO' && tick?.date === date && tick.is_trading_time && clock().trading) {
        const result = executePaper(state, trade, date, quotes)
        if (result.executed) { orders_executed++; continue }
      }
      makeProposal(state, { symbol: row.symbol, name: row.stock_name, side, suggested_price: price, suggested_quantity: quantity,
        source: 'STRATEGY', rationale }, date, quotes)
      proposals_created++
    }
    return { checked_strategies, proposals_created, orders_executed }
  })
}

export function overlayStockOverview(data: StockOverview): StockOverview {
  const { reports, watchlist } = load()
  return { ...data, in_watchlist: watchlist.some(row => row.symbol === data.symbol), reports: reports.filter(row => row.symbol === data.symbol) }
}

async function analyzeStock(rawSymbol: string, createOrder = true) {
  const symbol = stockCode(rawSymbol)
  const report = await analyze<AnalysisReport>('stock_report', { symbol })
  const date = clock().date
  const buy = createOrder && (report.rating === 'BUY' || report.rating === 'STRONG_BUY')
  const quotes = buy ? await quotesFor([symbol, ...paperSymbols(load().paper, date)]) : {}
  return mutate(state => {
    state.reports.unshift(report)
    const price = report.entry_price_low ?? report.latest_price
    const equity = paperSummary(state.paper, date, quotes).total_equity
    const budget = equity * Math.min(report.suggested_position_pct / 100, state.settings.max_single_position_pct)
    const lot = symbol.startsWith('68') ? 200 : 100
    const quantity = price > 0 ? Math.floor(budget / price / lot) * lot : 0
    const proposal = buy && quantity ? makeProposal(state, { symbol, name: report.name, side: 'BUY', source: 'AI_AGENT',
      suggested_price: price, suggested_quantity: quantity, confidence: report.confidence, rationale: report.final_verdict,
      stop_loss_price: report.stop_loss_price, take_profit_price: report.take_profit_price }, date, quotes) : null
    return { report, proposal }
  })
}

const readEmpty = async (_id?: number, signal?: AbortSignal): Promise<never[]> => {
  signal?.throwIfAborted()
  return []
}

export const cloudApi = {
  getGuardianAccounts, createGuardianAccount, getGuardianToday, getGuardianOverview, ackTodayItem,
  upsertGuardianHolding, patchGuardianHolding, deleteGuardianHolding, previewHoldingImport, confirmHoldingImport,
  runGuardianRiskScan: async (accountId: number) => {
    const state = load()
    accountFor(state, accountId)
    return { account_id: accountId, scans: state.holdings.filter(row => row.account_id === accountId).flatMap(row => unsupportedEvidence(row.symbol)) }
  },
  getStockRiskEvidence: async (symbol: string, signal?: AbortSignal) => {
    signal?.throwIfAborted()
    return { items: unsupportedEvidence(stockCode(symbol)) }
  },
  scanStockRiskEvidence: async (symbol: string) => ({ items: unsupportedEvidence(stockCode(symbol)) }),
  listGuardianManualTrades: readEmpty,
  getGuardianFills: (_accountId: number, _params?: unknown, signal?: AbortSignal) => readEmpty(undefined, signal),
  getExecutionStatus, listOrderIntents: readEmpty, listArmedConditions: readEmpty,
  getWatchlist, addWatchlist, removeWatchlist,
  getMonitorStatus, listMonitorRules, createMonitorRule, updateMonitorRule,
  setMonitorRuleStatus: (id: number, status: 'ACTIVE' | 'PAUSED') => updateMonitorRule(id, { status }),
  deleteMonitorRule, scanMonitorNow, listMonitorAlerts: async () => load().alerts, markMonitorAlertsRead,
  listJournal, createJournalMemory, deleteJournalMemory, reviewJournal,
  getTeamRoster, getAgentTeamsStatus, listTeamSessions, createTeamSession, getTeamSession, deleteTeamSession,
  getSettings, updateSettings, getTradesOverview, directTrade, createProposal, confirmProposal, rejectProposal, resetAccount,
  runBacktest, getBacktestRuns: async () => ({ items: load().runs }), diagnoseBacktestRun,
  listDeployedStrategies: async () => load().deployments, deployStrategy, setDeployedStrategyStatus, deleteDeployedStrategy, scanDeployedStrategies,
  analyzeStock,
  createOrderIntent: unavailable, confirmOrderIntent: unavailable, cancelOpenOrders: unavailable,
  haltExecution: unavailable, resumeExecution: unavailable, armCondition: unavailable, resumeCondition: unavailable, revokeCondition: unavailable,
  saveAgentTeamsProvider: unavailable, verifyAgentTeamsProvider: unavailable, updateAgentTeamsAgent: unavailable, createAgentTeamsWorker: unavailable,
  confirmResearchAction: unavailable, testLlm: unavailable, getLlmModels: unavailable,
  listRealHoldings: async () => [], createRealHolding: unavailable, updateRealHolding: unavailable, deleteRealHolding: unavailable,
  importHoldingsText: unavailable, importHoldingsImage: unavailable,
  listBriefings: async () => [], generateBriefing: unavailable, runDailyAnalysis: unavailable,
  getDashboard: unavailable, getScreenerPresets: unavailable, runScreener: unavailable,
  getRecommendations: unavailable, refreshRecommendations: unavailable,
}
