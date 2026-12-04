import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { createPortal } from 'react-dom'
import { ArrowUpRight, ChevronDown, FileUp, Plus, RefreshCw, ShieldAlert, Star } from 'lucide-react'
import {
  api, ApiError, fmtChinaTime, fmtPct, fmtYuan, pctClass,
  type ArmedCondition, type ExecutionStatus, type GuardianAccount, type GuardianHolding,
  type GuardianHoldingEdit, type GuardianTodayResponse, type JournalMemory, type MonitorAlert, type MonitorRule,
  type LiveQuoteTick, type LiveQuotesResponse, type MonitorStatus, type OrderIntent, type QuickStock, type RiskEvidence,
} from '../api/client'
import { HoldingImportDialog } from '../components/HoldingImportDialog'
import { MonitorRuleDialog } from '../components/MonitorRuleDialog'
import { defaultChartPeriod, marketClock, QuickPriceChart } from '../components/QuickPriceChart'
import type { useTodayEvents } from '../components/TodayPulsePanel'
import { WorkbenchDialog } from '../components/WorkbenchDialog'
import { fieldClass, panelClass, primaryButton, secondaryButton } from '../components/workbenchStyles'
import { coverageSummary, humanizeStatusText, quoteFreshness, riskDomainLabel, riskEvidenceStatus } from '../humanize'
import { armedKindLabels, armedPauseLabels, armedStatusLabels, executionIntentLabels, formatAlertMessage, monitorCondition, monitorStatusLabels } from '../monitorFormat'
import type { RouteNavigate } from '../navigation'
import './MyStocksPanel.css'

const accountModes = { MANUAL_TRACK: '手工跟踪', QMT_LIVE: 'QMT 实盘', QMT_SIM: 'QMT 仿真', PAPER: '模拟账本' }
const domains: RiskEvidence['domain'][] = ['DISCLOSURE', 'REDUCTION', 'UNLOCK', 'FINANCIAL', 'FUND_FLOW']
const severityLabels = { SUCCESS: '触价成交', BLOCK: '风控拦截', WARN: '异动预警', INFO: '触价提醒' }
const evidenceColors = { neutral: 'bg-slate-100 text-zinc-700', info: 'bg-blue-50 text-blue-900', warning: 'bg-amber-50 text-amber-950' }
const shares = new Intl.NumberFormat('zh-CN')
const price = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 4 })
const formatShares = (value?: number | null) => value == null ? '—' : shares.format(value)
const formatPrice = (value?: string | number | null) => value == null ? '—' : price.format(Number(value))
const badge = 'inline-flex rounded-md px-1.5 py-0.5 text-xs font-medium'
const linkButton = 'min-h-9 cursor-pointer rounded-md px-1.5 text-sm font-medium text-[#1D4ED8] hover:bg-blue-50 focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:opacity-50'
const ignoreRange = () => {}

type Stock = QuickStock
type StocksView = 'holdings' | 'alerts'
type RuleEditor = { stock?: Stock; holding?: GuardianHolding; reminder?: MonitorRule; armed?: ArmedCondition }
type RuleChange = { reminder: MonitorRule } | { armed: ArmedCondition; action: 'resume' | 'revoke' }
type StockRiskSnapshot = { items: RiskEvidence[]; failed?: boolean }

function isExpired(rule: ArmedCondition) {
  return !(Date.parse(rule.expires_at) > Date.now())
}

function recordIsVisible(alert: MonitorAlert, rules: MonitorRule[], accountId?: number) {
  if (alert.alert_type === 'ARMED_CONDITION') {
    return accountId != null && alert.message.includes(`账户 #${accountId} 持仓保护 #`)
  }
  if (alert.alert_type === 'ANOMALY') return true
  if (alert.rule_id == null) return false
  const rule = rules.find(rule => rule.id === alert.rule_id)
  return rule ? rule.execution_mode !== 'PAPER_AUTO' : alert.message.endsWith('，条件已满足。')
}

export function MyStocksPanel({ view, isFullWidth, enabled = true, accounts, accountId, accountsError, today, liveToday, todayError, todayEvents,
  execution, watchlist, liveQuotes, liveSymbols, focusRequest, monitorStatus, monitorEnabled, canCompose,
  onAccountChange, onOpenAddAccount, onNavigate, onRefreshAccounts, onTodayChanged, onExecutionChanged,
  onWatchlistChanged, onAskStock, onSwitchView }: {
  view: StocksView
  isFullWidth?: boolean
  enabled?: boolean
  accounts: GuardianAccount[]
  accountId?: number
  accountsError: string
  today?: GuardianTodayResponse
  liveToday?: GuardianTodayResponse
  todayEvents: ReturnType<typeof useTodayEvents>
  todayError?: string
  execution: ExecutionStatus | null
  watchlist?: Stock[]
  liveQuotes: LiveQuotesResponse['quotes']
  liveSymbols: Set<string>
  focusRequest?: { symbol?: string; protection?: boolean; armed?: boolean; nonce: number }
  monitorStatus?: MonitorStatus | null
  monitorEnabled?: boolean
  canCompose: boolean
  onAccountChange: (id: number) => void
  onNavigate: RouteNavigate
  onRefreshAccounts: () => Promise<void>
  onExecutionChanged: () => void | Promise<unknown>
  onWatchlistChanged: () => void | Promise<unknown>
  onOpenAddAccount: () => void
  onTodayChanged: () => void | Promise<void>
  onAskStock: (stock: QuickStock, prompt?: string) => void
  onSwitchView?: (view: StocksView) => void
}) {
  const [kind, setKind] = useState<'held' | 'watchlist'>('held')
  const [selectedSymbol, setSelectedSymbol] = useState<string>()
  const [eventsExpanded, setEventsExpanded] = useState(false)
  const [editing, setEditing] = useState<number | 'new'>()
  const [deleting, setDeleting] = useState<GuardianHolding>()
  const [importOpen, setImportOpen] = useState(false)
  const [editor, setEditor] = useState<RuleEditor>()
  const [ruleChange, setRuleChange] = useState<RuleChange>()
  const [rules, setRules] = useState<MonitorRule[]>()
  const [armed, setArmed] = useState<ArmedCondition[]>()
  const [alerts, setAlerts] = useState<MonitorAlert[]>()
  const [intents, setIntents] = useState<OrderIntent[]>([])
  const [monitorError, setMonitorError] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [stockRisk, setStockRisk] = useState<Record<string, StockRiskSnapshot>>({})
  const [period, setPeriod] = useState(defaultChartPeriod)
  const [line, setLine] = useState(false)
  const [chartQuote, setChartQuote] = useState<LiveQuoteTick>()
  const protectionRef = useRef<HTMLElement>(null)
  const dossierRef = useRef<HTMLElement>(null)
  const allRulesRef = useRef<HTMLElement>(null)
  const requestVersion = useRef(0)

  const account = today?.account ?? accounts.find(row => row.id === accountId)
  const manual = account?.mode === 'MANUAL_TRACK'
  const qmt = account?.mode === 'QMT_LIVE' || account?.mode === 'QMT_SIM'
  const holdings = liveToday?.holdings ?? today?.holdings ?? []
  const summary = liveToday?.summary ?? today?.summary
  const holdingBySymbol = new Map(holdings.map(holding => [holding.symbol, holding]))
  const watchBySymbol = new Map(watchlist?.map(stock => [stock.symbol, stock]))
  const monitorRules = (rules ?? []).filter(rule => rule.execution_mode !== 'PAPER_AUTO')
  const conditions = armed ?? []
  const list: Stock[] = kind === 'held' ? holdings : watchlist ?? []
  const activeSymbol = selectedSymbol ?? list[0]?.symbol
  const sessionDate = marketClock().date
  const batchQuote = activeSymbol ? liveQuotes[activeSymbol] : undefined
  const activeQuote = chartQuote && chartQuote.symbol === activeSymbol && (!batchQuote || chartQuote.as_of >= batchQuote.as_of)
    ? chartQuote : batchQuote?.date === sessionDate ? batchQuote : undefined
  const holding = activeSymbol ? holdingBySymbol.get(activeSymbol) : undefined
  const unheldSymbol = enabled && view === 'holdings' && !holding ? activeSymbol : undefined
  const watching = activeSymbol ? watchBySymbol.get(activeSymbol) : undefined
  const activeAlert = alerts?.find(alert => alert.symbol === activeSymbol && recordIsVisible(alert, rules ?? [], account?.id))
  const stock = activeSymbol ? holding ?? watching ?? monitorRules.find(rule => rule.symbol === activeSymbol)
    ?? conditions.find(rule => rule.symbol === activeSymbol) ?? activeAlert ?? { symbol: activeSymbol, name: activeSymbol } : undefined
  const stockRules = monitorRules.filter(rule => rule.symbol === activeSymbol)
  const stockConditions = conditions.filter(rule => rule.symbol === activeSymbol)
  const riskSnapshot = activeSymbol ? stockRisk[activeSymbol] : undefined
  const riskLoading = Boolean(unheldSymbol && !riskSnapshot)
  const { events, dismissedCount, dismiss, dismissError } = todayEvents
  const visibleEvents = eventsExpanded ? events : events.slice(0, 4)
  const gaps = today?.coverage_gaps
  const coverageText = gaps && coverageSummary({ ...gaps, total_unscanned: gaps.unscanned_count })
  const visibleAlerts = alerts?.filter(alert => recordIsVisible(alert, rules ?? [], account?.id)) ?? []
  const halted = Boolean(execution?.is_halted || today?.execution_alert.is_halted)
  const unresolved = execution?.unresolved_unknown_count ?? today?.execution_alert.unresolved_unknown_count ?? 0
  const unknownIntents = intents.filter(intent => intent.status === 'UNKNOWN')
  const liveText = monitorEnabled === false ? '自动巡检已关闭' : !monitorStatus ? undefined
    : monitorStatus.is_trading_time ? `交易时段每 ${monitorStatus.interval_seconds} 秒巡检` : '非交易时段待机'

  const refreshRules = useCallback(async () => {
    const version = ++requestVersion.current
    const [reminders, grants, records, orders] = await Promise.allSettled([
      api.listMonitorRules(),
      qmt && accountId != null ? api.listArmedConditions(accountId) : Promise.resolve([]),
      view === 'alerts' ? api.listMonitorAlerts() : Promise.resolve(undefined),
      view === 'alerts' ? api.listOrderIntents(accountId) : Promise.resolve(undefined),
    ])
    if (version !== requestVersion.current) return
    if (reminders.status === 'fulfilled') setRules(reminders.value)
    if (grants.status === 'fulfilled') setArmed(grants.value)
    if (records.status === 'fulfilled' && records.value) setAlerts(records.value)
    if (orders.status === 'fulfilled' && orders.value) setIntents(orders.value)
    const failures = [
      reminders.status === 'rejected' && '提醒规则', grants.status === 'rejected' && '卖出授权',
      records.status === 'rejected' && '触发记录', orders.status === 'rejected' && '委托记录',
    ].filter(Boolean)
    setMonitorError(failures.length ? `${failures.join('、')}暂未更新，将自动重试。` : '')
  }, [accountId, qmt, view])

  useEffect(() => {
    if (!enabled) return
    void refreshRules()
    const timer = window.setInterval(() => void refreshRules(), (monitorStatus?.interval_seconds ?? 15) * 1000)
    return () => {
      window.clearInterval(timer)
      requestVersion.current++
    }
  }, [enabled, refreshRules, monitorStatus?.interval_seconds])

  useEffect(() => {
    if (!unheldSymbol || riskSnapshot) return
    const request = new AbortController()
    api.getStockRiskEvidence(unheldSymbol, request.signal).then(({ items }) => {
      if (!request.signal.aborted) setStockRisk(previous => ({ ...previous, [unheldSymbol]: { items } }))
    }).catch(() => {
      if (!request.signal.aborted) setStockRisk(previous => ({
        ...previous, [unheldSymbol]: { items: previous[unheldSymbol]?.items ?? [], failed: true },
      }))
    })
    return () => request.abort()
  }, [unheldSymbol, riskSnapshot])

  useEffect(() => {
    if (!focusRequest) return
    setSelectedSymbol(focusRequest.symbol)
    setEditing(undefined)
    if (focusRequest.symbol) {
      const held = today?.holdings.some(row => row.symbol === focusRequest.symbol)
      setKind(!held && watchlist?.some(row => row.symbol === focusRequest.symbol) ? 'watchlist' : 'held')
    }
    const frame = window.requestAnimationFrame(() => {
      if (focusRequest.protection) {
        const panel = focusRequest.symbol ? protectionRef.current : allRulesRef.current
        const authorization = focusRequest.armed && panel?.querySelector('[data-armed-protection]')
        if (authorization) authorization.scrollIntoView({ block: 'start' })
        else panel?.scrollIntoView({ block: 'start' })
      } else if (focusRequest.symbol) {
        dossierRef.current?.scrollIntoView({ block: 'nearest' })
      }
    })
    return () => window.cancelAnimationFrame(frame)
  }, [focusRequest])

  async function reload() {
    await Promise.all([onExecutionChanged(), onRefreshAccounts(), refreshRules()])
  }

  async function mutate(action: () => Promise<string>, refresh: () => void | Promise<void> = reload) {
    if (busy) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      setNotice(await action())
      setEditing(undefined)
      setDeleting(undefined)
      setRuleChange(undefined)
      await refresh()
    } catch (failure) {
      setError(failure instanceof ApiError && failure.status === 409
        ? '账户版本已更新，请刷新并核对最新状态后重试。'
        : humanizeStatusText(failure instanceof Error ? failure.message : '操作失败，请重试。'))
    } finally {
      setBusy(false)
    }
  }

  function selectStock(symbol: string, fromAlerts = false) {
    setSelectedSymbol(symbol)
    if (fromAlerts) {
      setKind(!holdingBySymbol.has(symbol) && watchBySymbol.has(symbol) ? 'watchlist' : 'held')
      onSwitchView?.('holdings')
    }
    setEditing(undefined)
    setError('')
  }

  function protectionTag(symbol: string) {
    const hasGrant = qmt && conditions.some(rule => rule.symbol === symbol && rule.status === 'ARMED' && !isExpired(rule))
    if (hasGrant) return <span className={`${badge} bg-blue-50 text-blue-900`}>自动卖出已授权{halted && ' · 已暂停执行'}</span>
    if (monitorRules.some(rule => rule.symbol === symbol && rule.status === 'ACTIVE')) {
      return <span className={`${badge} bg-blue-50 text-[#1D4ED8]`}>提醒已开</span>
    }
    const row = holdingBySymbol.get(symbol)
    if (row?.stop_loss_price != null || row?.take_profit_price != null) {
      return <span className={`${badge} bg-slate-100 text-zinc-700`}>{rules && (!qmt || armed) ? '仅计划价' : '规则状态待确认'}</span>
    }
    return null
  }

  function saveRule(message: string) {
    setEditor(undefined)
    setNotice(message)
    void Promise.all([refreshRules(), onExecutionChanged()])
  }

  const ruleActions = {
    busy,
    onSelect: (symbol: string) => selectStock(symbol, true),
    onEdit: (reminder: MonitorRule) => setEditor({ reminder }),
    onToggle: (rule: MonitorRule) => void mutate(async () => {
      await api.setMonitorRuleStatus(rule.id, rule.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE')
      return rule.status === 'ACTIVE' ? '已暂停提醒。' : '已恢复提醒。'
    }),
    onDelete: (reminder: MonitorRule) => { setError(''); setRuleChange({ reminder }) },
    onRearm: (rule: ArmedCondition) => setEditor({ stock: rule, holding: holdingBySymbol.get(rule.symbol), armed: rule }),
    onArmedChange: (rule: ArmedCondition, action: 'resume' | 'revoke') => { setError(''); setRuleChange({ armed: rule, action }) },
  }
  const changeTitle = ruleChange && ('reminder' in ruleChange ? '删除提醒规则' : ruleChange.action === 'resume' ? '恢复卖出保护' : '撤销卖出授权')

  return <div className="my-stocks-panel min-w-0 space-y-4">
    {(halted || unresolved > 0) && <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">
      <span className="inline-flex items-center gap-2"><ShieldAlert size={16} className="shrink-0" aria-hidden="true" />
        <span>{halted && '实盘执行已暂停。'}{unresolved > 0 && <>有 <strong className="font-num">{unresolved}</strong> 笔委托状态待核对。</>}</span>
      </span>
      <button type="button" className={secondaryButton} onClick={() => onNavigate({ tab: 'settings' })}>查看执行状态</button>
    </div>}
    {(accountsError || todayError) && <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">
      <span className="break-words">{humanizeStatusText(todayError || accountsError)}{today && ' 下方为上次读取的结果。'}</span>
      <button type="button" className={secondaryButton} disabled={busy} onClick={() => void mutate(async () => '已重新读取股票与规则。')}>重试</button>
    </div>}
    {monitorError && <p role="status" className="break-words rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-950">{monitorError}</p>}
    {error && !deleting && !ruleChange && <p role="alert" className="break-words rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">{error}</p>}
    {notice && <p role="status" className="font-num break-words rounded-lg border border-blue-100 bg-blue-50 px-3 py-2 text-sm text-blue-900">{notice}</p>}

    {view === 'alerts' ? <>
      <section className="today-card" aria-labelledby="today-events-title">
        <header className="today-card-heading">
          <h3 id="today-events-title">需要留意</h3>
          {events.length > 0 && <span className="today-event-count font-num">{events.length} 条</span>}
        </header>
        {events.length > 0 ? <ul className="today-events" id="today-event-list">
          {visibleEvents.map(event => <li key={event.item_key}>
            <strong className="font-num">{humanizeStatusText(event.type === 'MONITOR_ALERT' ? formatAlertMessage(event.title) : event.title)}</strong>
            <div className="today-event-meta">
              <span><span className="font-num">{event.symbol}</span> · {event.type === 'MONITOR_ALERT' ? '已触发提醒' : '风险事项'} · <time className="font-num" dateTime={event.occurred_at}>{fmtChinaTime(event.occurred_at)}</time></span>
              <div role="group" aria-label="处理事项" className="today-event-actions">
                <button type="button" onClick={() => selectStock(event.symbol, true)}>查看</button>
                <button type="button" onClick={() => void dismiss(event, 'ACK')}>看过</button>
                <button type="button" onClick={() => void dismiss(event, 'SNOOZE_CLOSE')}>收盘再看</button>
              </div>
            </div>
          </li>)}
        </ul> : <p className="today-note">{!today && !todayError ? '正在读取事项…' : today ? '暂无需要留意的事项。' : '暂时无法读取事项。'}</p>}
        {events.length > 4 && <button type="button" className="today-event-toggle font-num" aria-expanded={eventsExpanded} aria-controls="today-event-list"
          onClick={() => setEventsExpanded(value => !value)}>
          {eventsExpanded ? '收起其余事项' : `展开其余 ${events.length - 4} 条`}<ChevronDown size={15} aria-hidden="true" />
        </button>}
        {dismissedCount > 0 && <p className="today-note" role="status">已处理 <span className="font-num">{dismissedCount}</span> 条</p>}
        {dismissError && <p className="today-error" role="alert">{dismissError}</p>}
        {coverageText && <footer className="today-coverage">
          <span className="font-num">{coverageText}</span>
          {account && <button type="button" className={secondaryButton} disabled={busy} onClick={() => void mutate(async () => {
            await api.runGuardianRiskScan(account.id)
            return '核查已完成。'
          }, onTodayChanged)}>立即核查</button>}
        </footer>}
      </section>

      <section id="all-stock-rules" ref={allRulesRef} className={panelClass} aria-labelledby="all-stock-rules-heading">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200 p-3 sm:p-4">
          <div><h2 id="all-stock-rules-heading" className="font-semibold">全部盯盘规则与触发记录</h2>
            {liveText && <p className="font-num mt-1 text-xs text-zinc-600">{liveText}</p>}
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={secondaryButton} disabled={busy} onClick={() => void mutate(async () => {
              const result = await api.scanMonitorNow(true)
              return result.skipped ? humanizeStatusText(result.reason) : `巡检完成 · 检查 ${result.checked_rules} 条 · 触发 ${result.triggered_rules} 条 · 异动 ${result.anomalies} 条`
            })}><RefreshCw size={15} aria-hidden="true" />立即巡检一次</button>
            <button type="button" className={primaryButton} disabled={busy} onClick={() => setEditor({})}><Plus size={15} aria-hidden="true" />新建规则</button>
          </div>
        </div>
        {unknownIntents.length > 0 && <div className="space-y-1 border-b border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-950">
          <h3 className="font-semibold">待核对委托</h3>
          {unknownIntents.map(intent => <p key={intent.id} className="font-num break-words">#{intent.id} · {intent.symbol} · {intent.side === 'SELL' ? '卖出' : '买入'} {formatShares(intent.quantity)} 股{intent.broker_order_id && ` · 券商编号 ${intent.broker_order_id}`}</p>)}
        </div>}
        <div className="my-stocks-lower-grid p-3 sm:p-4">
          <ProtectionRules reminders={monitorRules} conditions={conditions} intents={intents} qmt={qmt} halted={halted}
            loading={!rules && !monitorError} {...ruleActions} />
          <section className="min-w-0 rounded-lg border border-zinc-200" aria-label="触发记录">
            <h3 className="rounded-t-lg border-b border-zinc-200 bg-slate-50 px-3 py-2.5 text-sm font-semibold">触发记录</h3>
            {visibleAlerts.length ? <ol className="max-h-[28rem] divide-y divide-zinc-200 overflow-y-auto">
              {visibleAlerts.map(alert => <li key={alert.id} className="space-y-1 px-3 py-2.5 text-xs text-zinc-700">
                <div className="flex flex-wrap items-center gap-x-2">
                  <button type="button" className={`${linkButton} min-h-8 px-0`} onClick={() => selectStock(alert.symbol, true)}>{alert.name || alert.symbol}</button>
                  <span className={`${badge} ${alert.severity === 'BLOCK' || alert.severity === 'WARN' ? evidenceColors.warning : evidenceColors.neutral}`}>{severityLabels[alert.severity]}</span>
                  {!alert.is_read && <button type="button" className={`${linkButton} ml-auto min-h-8 text-xs`} disabled={busy} onClick={() => void mutate(async () => {
                    await api.ackTodayItem({ account_id: account?.id, item_key: `alert:${alert.id}`, action: 'ACK' })
                    return '已标为看过。'
                  })}>看过<span className="sr-only">此提醒</span></button>}
                </div>
                <p className="font-num wrap-anywhere leading-relaxed">{humanizeStatusText(formatAlertMessage(alert.message))}</p>
                <time className="font-num" dateTime={alert.created_at}>{fmtChinaTime(alert.created_at)}</time>
              </li>)}
            </ol> : <p className="px-3 py-4 text-sm text-zinc-600">{!alerts && !monitorError ? '正在读取触发记录…' : '暂无触发记录。'}</p>}
          </section>
        </div>
      </section>
    </> : <>
      <section className={panelClass} aria-label="持仓账本与股票列表">
        <div className="my-stocks-top-bar">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            {accounts.length > 0 && <span className="min-w-0">
              <select aria-label="切换持仓账本" value={accountId ?? account?.id ?? ''}
                onChange={event => onAccountChange(Number(event.target.value))}
                className="font-num w-full max-w-44 rounded-lg border border-zinc-200 bg-white px-2.5 py-1.5 text-sm font-medium text-zinc-800 outline-none focus:border-[#1D4ED8] focus:ring-2 focus:ring-blue-600/20">
                {accounts.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            </span>}
            <button type="button" className={secondaryButton} onClick={onOpenAddAccount}><Plus size={15} aria-hidden="true" />新建账本</button>
            {account && <span className="text-xs text-zinc-600">{accountModes[account.mode]}{account.coverage === 'PARTIAL' && ' · 部分数据待补齐'}</span>}
          </div>
          {summary && <dl className="my-stocks-account-metrics">
            <Metric label="总持仓市值" value={fmtYuan(summary.total_market_value)} />
            <Metric label="今日盈亏" value={fmtYuan(summary.today_pnl, true)} color={pctClass(summary.today_pnl)} />
            <Metric label="总浮盈" value={fmtYuan(summary.total_pnl, true)} color={pctClass(summary.total_pnl)} />
          </dl>}
        </div>
        <div className="my-stocks-actions">
          <div role="group" aria-label="股票筛选" className="inline-flex gap-1 rounded-lg bg-slate-100 p-0.5">
            {(['held', 'watchlist'] as const).map(value => <button type="button" key={value} aria-pressed={kind === value}
              className={`min-h-8 cursor-pointer whitespace-nowrap rounded-md px-2 text-sm font-medium focus-visible:outline-2 focus-visible:outline-[#1D4ED8] ${kind === value ? 'bg-white text-[#1D4ED8] shadow-sm' : 'text-zinc-700 hover:bg-slate-50'}`}
              onClick={() => { if (kind !== value) { setKind(value); setSelectedSymbol(undefined); setEditing(undefined); setError('') } }}>
              {value === 'held' ? '全部持有' : '仅自选'}
              <span className="font-num ml-1 text-xs">{value === 'held' ? holdings.length : watchlist?.length ?? '—'}</span>
            </button>)}
          </div>
          {manual && <div className="flex flex-wrap items-center gap-2">
            <button type="button" className={primaryButton} disabled={busy} onClick={() => { setEditing('new'); setError('') }}><Plus size={15} aria-hidden="true" />记一笔</button>
            <button type="button" className={secondaryButton} disabled={busy} onClick={() => setImportOpen(true)}><FileUp size={15} aria-hidden="true" />导入持仓</button>
            {today && today.pending_import_batches_count > 0 && <p className="text-xs text-zinc-600">待确认导入 <span className="font-num">{today.pending_import_batches_count}</span> 批</p>}
          </div>}
        </div>
        {editing === 'new' && account && <HoldingEditor busy={busy} onCancel={() => setEditing(undefined)} onSave={(values, symbol) => void mutate(async () => {
          const added = await api.upsertGuardianHolding(account.id, { ...values, symbol, quantity: values.quantity ?? null, base_revision: account.revision })
          setKind('held')
          setSelectedSymbol(added.symbol)
          return '持仓已录入。'
        })} />}
        {list.length ? <div className="my-stocks-rail" role="group" aria-label="选择股票">
          {list.map(row => {
            const held = holdingBySymbol.get(row.symbol)
            const tick = liveQuotes[row.symbol]?.date === sessionDate ? liveQuotes[row.symbol] : undefined
            const change = tick?.change_pct ?? held?.current_change_pct
            const currentPrice = tick?.price ?? held?.current_price
            const risk = held?.risk ?? stockRisk[row.symbol]?.items ?? []
            const events = risk.reduce((count, item) => count + item.events.length, 0)
            const tag = protectionTag(row.symbol)
            const selected = activeSymbol === row.symbol
            return <button key={row.symbol} type="button" aria-current={selected ? 'true' : undefined}
              onClick={() => selectStock(row.symbol)} className="my-stocks-rail-item">
              <div className="flex min-w-0 items-baseline justify-between gap-2">
                <strong className="font-num min-w-0 truncate text-sm">{row.name || row.symbol}</strong>
                {change != null && <span className={`font-num shrink-0 text-xs ${pctClass(change)}`}>{fmtPct(change)}</span>}
              </div>
              <div className="font-num mt-0.5 flex flex-wrap gap-x-2 text-xs text-zinc-600">
                <span>{row.symbol}</span>{held && <span>{held.quantity == null ? '股数待补充' : `${formatShares(held.quantity)} 股`}</span>}
                {currentPrice != null && <span>{fmtYuan(currentPrice)}</span>}
              </div>
              {(tag || events > 0) && <div className="mt-1.5 flex flex-wrap items-center gap-1">
                {tag}
                {events > 0 && <span className={`${badge} ${evidenceColors.warning}`}><span className="font-num">{events}</span>条风险</span>}
              </div>}
            </button>
          })}
        </div> : <p className="p-4 text-sm text-zinc-600">{kind === 'held' ? !today && !todayError ? '正在读取持仓…' : todayError ? '暂时无法读取持仓。'
          : manual ? '还没有持仓，可记一笔或导入持仓。' : '此账户暂无已同步持仓。'
          : watchlist ? '还没有自选，可搜索股票后加入。' : '正在读取自选…'}</p>}
      </section>

      {stock && <article ref={dossierRef} aria-labelledby="stock-dossier-title" className="min-w-0 space-y-3">
        <section className={panelClass}>
          <div className="flex flex-wrap items-start justify-between gap-3 p-3 sm:p-4">
            <div className="min-w-0">
              <h2 id="stock-dossier-title" className="font-num break-words text-xl font-semibold tracking-tight">{stock.name || stock.symbol}</h2>
              <p className="font-num mt-1 text-sm text-zinc-600">{holding ? `${holding.exchange} ` : ''}{stock.symbol}</p>
            </div>
            <div className="flex flex-wrap gap-2">
              <button type="button" className={secondaryButton} aria-pressed={Boolean(watching)} disabled={busy || !watchlist}
                onClick={() => void mutate(async () => {
                  if (watching) await api.removeWatchlist(stock.symbol)
                  else await api.addWatchlist({ symbol: stock.symbol, name: stock.name || undefined })
                  setSelectedSymbol(stock.symbol)
                  await onWatchlistChanged()
                  return watching ? '已移出自选。' : '已加入自选。'
                })}><Star size={16} className={watching ? 'fill-current text-[#1D4ED8]' : ''} aria-hidden="true" />{watching ? '已自选' : '加入自选'}</button>
              <button type="button" className={primaryButton} disabled={!canCompose || busy} onClick={() => onAskStock({ symbol: stock.symbol, name: stock.name })}>
                带入对话追问<ArrowUpRight size={16} aria-hidden="true" />
              </button>
            </div>
          </div>
          {holding ? <>
            <dl className="my-stocks-metrics gap-3 border-t border-zinc-200 px-3 py-3 text-sm sm:px-4">
              <Metric label="持仓 / 可卖" value={`${formatShares(holding.quantity)} / ${formatShares(holding.sellable)}`} />
              <Metric label="现价" value={formatPrice(holding.current_price)} color={pctClass(holding.current_change_pct)} />
              <Metric label="平均成本" value={formatPrice(holding.avg_cost)} />
              <Metric label="浮动盈亏" value={fmtYuan(holding.pnl, true)} color={pctClass(holding.pnl)} />
              <Metric label="持仓市值" value={fmtYuan(holding.market_value)} />
              <Metric label="今日盈亏" value={fmtYuan(holding.today_pnl, true)} color={pctClass(holding.today_pnl)} />
              <Metric label="计划止损" value={formatPrice(holding.stop_loss_price)} />
              <Metric label="计划止盈" value={formatPrice(holding.take_profit_price)} />
            </dl>
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-zinc-200 px-3 py-2 sm:px-4">
              <p className="break-words text-xs text-zinc-600">{quoteFreshness(holding.quote_status)}{holding.quote_as_of && <time className="font-num ml-2" dateTime={holding.quote_as_of}>{fmtChinaTime(holding.quote_as_of)}</time>}</p>
              {manual && <div className="flex flex-wrap gap-1">
                <button type="button" className={linkButton} disabled={busy} aria-expanded={editing === holding.id} onClick={() => { setEditing(holding.id); setError('') }}>编辑持仓</button>
                <button type="button" className={`${linkButton} text-red-700 hover:bg-red-50`} disabled={busy} onClick={() => { setDeleting(holding); setError('') }}>删除持仓</button>
              </div>}
            </div>
            {editing === holding.id && account && <HoldingEditor key={holding.id} holding={holding} busy={busy} onCancel={() => setEditing(undefined)}
              onSave={values => void mutate(async () => {
                await api.patchGuardianHolding(account.id, holding.id, { ...values, base_revision: account.revision })
                return '持仓已更新。'
              })} />}
          </> : <div className="flex flex-wrap items-baseline gap-x-2 border-t border-zinc-200 px-3 py-2.5 text-sm text-zinc-600 sm:px-4">
            <span>当前账户未持有此股票。</span>
            {activeQuote && <span className={`font-num ${pctClass(activeQuote.change_pct)}`}>
              {fmtYuan(activeQuote.price)} · {fmtPct(activeQuote.change_pct)}
            </span>}
          </div>}
        </section>

        <div className="min-w-0">
          <QuickPriceChart key={stock.symbol} symbol={stock.symbol} period={period} onPeriod={setPeriod} line={line} onLine={setLine}
            height={isFullWidth ? 340 : 240} enabled={enabled} batched={liveSymbols.has(stock.symbol)} liveTick={liveQuotes[stock.symbol]} onLiveQuote={setChartQuote}
            holding={holding} onRange={ignoreRange} onAsk={prompt => onAskStock(stock, prompt)} busy={!canCompose || busy} />
        </div>

        <div className="my-stocks-lower-grid">
          <div className="min-w-0 space-y-3">
            <section ref={protectionRef} className={`${panelClass} p-3 sm:p-4`} aria-labelledby="stock-protection-heading">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h3 id="stock-protection-heading" className="font-semibold">保护与提醒</h3>
                <button type="button" className={secondaryButton} disabled={busy} onClick={() => setEditor({ stock, holding })}><Plus size={15} aria-hidden="true" />新建规则</button>
              </div>
              <ProtectionRules reminders={stockRules} conditions={stockConditions} qmt={qmt && Boolean(holding || stockConditions.length)} halted={halted}
                intents={intents} loading={!rules && !monitorError} {...ruleActions} onSelect={undefined} />
            </section>
            <StockDisciplineMemory key={`${account?.id ?? 'legacy'}:${stock.symbol}`} accountId={account?.id}
              symbol={stock.symbol} onNavigate={onNavigate} />
          </div>
          <div className="min-w-0">
            <section className={panelClass} aria-labelledby="stock-risk-heading">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200 p-3 sm:px-4">
                <h3 id="stock-risk-heading" className="font-semibold">风险证据</h3>
                {(account || !holding) && <button type="button" className={secondaryButton} disabled={busy || riskLoading} onClick={() => void mutate(async () => {
                  if (holding && account) await api.runGuardianRiskScan(account.id)
                  else {
                    const { items } = await api.scanStockRiskEvidence(stock.symbol)
                    setStockRisk(previous => ({ ...previous, [stock.symbol]: { items } }))
                  }
                  return '检查已完成，请查看各领域的数据覆盖。'
                })}><RefreshCw size={15} aria-hidden="true" />{holding ? '检查持仓风险' : '检查个股风险'}</button>}
              </div>
              {!holding && riskSnapshot?.failed && <p role="status" className="border-b border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-950">个股风险证据暂未更新，可重新检查。</p>}
              {riskLoading ? <p role="status" className="p-3 text-sm text-zinc-600">正在读取风险证据…</p>
                : <RiskEvidenceList items={holding?.risk ?? riskSnapshot?.items ?? []} />}
            </section>
          </div>
        </div>
      </article>}
    </>}

    {(importOpen || deleting || editor || ruleChange) && createPortal(<>
      {account && importOpen && <HoldingImportDialog accountId={account.id} revision={account.revision} holdings={holdings}
        onClose={() => { setImportOpen(false); void reload() }} onRefresh={reload}
        onConfirmed={() => { setImportOpen(false); setKind('held'); setNotice('导入已确认，正在刷新持仓。'); void reload() }} />}
      {deleting && account && <WorkbenchDialog title="删除本地持仓" busy={busy} error={error} onClose={() => { setDeleting(undefined); setError('') }}>
        <p className="break-words text-sm text-zinc-700">将从 {account.name} 移除 {deleting.name || deleting.symbol} 的持仓记录。券商委托和成交单独记录。</p>
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          <button type="button" className={secondaryButton} disabled={busy} onClick={() => { setDeleting(undefined); setError('') }}>返回</button>
          <button type="button" className={`${secondaryButton} text-red-700`} disabled={busy} onClick={() => void mutate(async () => {
            await api.deleteGuardianHolding(account.id, deleting.id, account.revision)
            if (!watchBySymbol.has(deleting.symbol)) setSelectedSymbol(undefined)
            return '持仓已删除。'
          })}>确认删除</button>
        </div>
      </WorkbenchDialog>}
      {editor && <MonitorRuleDialog arm={Boolean(editor.armed)} initialAccountId={account?.id} initialStock={editor.stock}
        initialRule={editor.reminder} initialCondition={editor.armed} initialStopLoss={editor.holding?.stop_loss_price}
        initialQuantity={editor.holding?.sellable} onClose={() => setEditor(undefined)}
        onCreated={() => saveRule('提醒规则已保存。')} onArmed={() => saveRule('自动卖出授权已保存。')} />}
      {ruleChange && changeTitle && <WorkbenchDialog title={changeTitle} busy={busy} error={error} onClose={() => { setRuleChange(undefined); setError('') }}>
        {'reminder' in ruleChange ? <p className="break-words text-sm text-zinc-700">确认删除 {ruleChange.reminder.name || ruleChange.reminder.symbol} 的提醒规则？</p>
          : <div className="space-y-2 text-sm text-zinc-700">
            <p>{ruleChange.armed.name || ruleChange.armed.symbol} · {armedKindLabels[ruleChange.armed.rule_kind]}</p>
            <p>{ruleChange.action === 'resume' ? '恢复后，条件满足时可自动委托卖出。移动止盈将重新记录高水位。' : '撤销后将停止评估此规则。已发出的委托可在系统设置处理。'}</p>
          </div>}
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          <button type="button" className={secondaryButton} disabled={busy} onClick={() => { setRuleChange(undefined); setError('') }}>取消</button>
          <button type="button" className={primaryButton} disabled={busy} onClick={() => void mutate(async () => {
            if ('reminder' in ruleChange) {
              await api.deleteMonitorRule(ruleChange.reminder.id)
              return '提醒规则已删除。'
            }
            if (ruleChange.action === 'resume') {
              await api.resumeCondition(ruleChange.armed.id)
              return '已恢复卖出保护。'
            }
            await api.revokeCondition(ruleChange.armed.id)
            return '卖出授权已撤销。'
          })}>{busy ? '处理中…' : '确认'}</button>
        </div>
      </WorkbenchDialog>}
    </>, document.body)}
  </div>
}

function StockDisciplineMemory({ accountId, symbol, onNavigate }: { accountId?: number; symbol: string; onNavigate: RouteNavigate }) {
  const [memories, setMemories] = useState<JournalMemory[]>()
  const [loadError, setLoadError] = useState(false)

  useEffect(() => {
    const request = new AbortController()
    api.listJournal(request.signal, { account_id: accountId, symbol }).then((rows) => {
      if (!request.signal.aborted) setMemories(rows.slice(0, 3))
    }).catch(() => {
      if (!request.signal.aborted) setLoadError(true)
    })
    return () => request.abort()
  }, [accountId, symbol])

  return <section className={panelClass} aria-labelledby="stock-discipline-heading">
    <div className="flex flex-wrap items-center justify-between gap-x-3 border-b border-zinc-200 px-3 py-2 sm:px-4">
      <h3 id="stock-discipline-heading" className="text-sm font-semibold">历史纪律与教训</h3>
      <button type="button" className={`${linkButton} min-h-11`} onClick={() => onNavigate({ tab: 'trade-desk', tradeDeskSubTab: 'journal', accountId, symbol })}>
        去账本与复盘记一笔 <ArrowUpRight size={14} className="inline" aria-hidden="true" />
      </button>
    </div>
    {memories?.length ? <ul className="divide-y divide-zinc-200">
      {memories.map((memory) => <li key={memory.id} className="min-w-0 px-3 py-2.5 sm:px-4">
        <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1">
          <h4 className="min-w-0 wrap-anywhere text-sm font-medium">{memory.title}</h4>
          <time className="font-num text-xs text-zinc-600" dateTime={memory.created_at}>{fmtChinaTime(memory.created_at)}</time>
        </div>
        <p className="mt-1 line-clamp-3 wrap-anywhere whitespace-pre-line text-sm text-zinc-700">{memory.content}</p>
      </li>)}
    </ul> : <p role="status" className="px-3 py-3 text-sm text-zinc-600 sm:px-4">{loadError ? '历史纪律暂时无法读取。' : memories ? '该标的暂无纪律记录。' : '正在读取纪律记录…'}</p>}
  </section>
}

function Metric({ label, value, color = '' }: { label: string; value: string; color?: string }) {
  return <div className="min-w-0">
    <dt className="text-xs text-zinc-600">{label}</dt>
    <dd className={`font-num mt-0.5 break-words font-medium ${color}`}>{value}</dd>
  </div>
}

function RiskEvidenceList({ items }: { items: RiskEvidence[] }) {
  return <ul className="divide-y divide-zinc-200">
    {domains.map(domain => {
      const item = items.find(value => value.domain === domain)
      const status = item ? riskEvidenceStatus(item) : { label: '尚未核查', tone: 'neutral' } as const
      const asOf = item?.as_of ?? item?.fetched_at
      return <li key={domain} className="space-y-1.5 p-3 text-sm sm:px-4">
        <div className="flex flex-wrap items-center gap-2"><strong>{riskDomainLabel(domain)}</strong>
          <span className={`${badge} ${evidenceColors[status.tone]}`}>{status.label}</span>
          {!!item?.events.length && <span className={`${badge} ${evidenceColors.warning}`}><span className="font-num mr-1">{item.events.length}</span>条风险事件</span>}
        </div>
        {item?.fetch_id != null && <>
          <p className="break-words text-zinc-700">{humanizeStatusText(item.verdict)}</p>
          {asOf && <p className="font-num break-words text-xs text-zinc-600">数据时间 {fmtChinaTime(asOf)} · 覆盖 {item.window_start} 至 {item.window_end}</p>}
          {item.detail && <p className="break-words text-xs text-zinc-600">{humanizeStatusText(item.detail)}</p>}
        </>}
        {item?.events.map(event => <div key={event.id} className="break-words text-sm">
          <time className="font-num mr-2 text-xs text-zinc-600" dateTime={event.event_date}>{event.event_date}</time>
          {event.source_url && /^https?:\/\//i.test(event.source_url)
            ? <a className="text-[#1D4ED8] underline" href={event.source_url} target="_blank" rel="noreferrer">{humanizeStatusText(event.title)}</a>
            : humanizeStatusText(event.title)}
          <span className="text-xs text-zinc-600"> · {event.source}</span>
        </div>)}
      </li>
    })}
  </ul>
}

function ProtectionRules({ reminders, conditions, intents = [], qmt, halted, loading, busy,
  onSelect, onEdit, onToggle, onDelete, onRearm, onArmedChange }: {
  reminders: MonitorRule[]
  conditions: ArmedCondition[]
  intents?: OrderIntent[]
  qmt: boolean
  halted: boolean
  loading: boolean
  busy: boolean
  onSelect?: (symbol: string) => void
  onEdit: (rule: MonitorRule) => void
  onToggle: (rule: MonitorRule) => void
  onDelete: (rule: MonitorRule) => void
  onRearm: (rule: ArmedCondition) => void
  onArmedChange: (rule: ArmedCondition, action: 'resume' | 'revoke') => void
}) {
  return <div className="min-w-0 space-y-3">
    <div className="rounded-lg border border-zinc-200">
      <h4 className="rounded-t-lg border-b border-zinc-200 bg-slate-50 px-3 py-2.5 text-sm font-semibold">仅提醒，不下单</h4>
      {reminders.length ? <ul className="divide-y divide-zinc-200">
        {reminders.map(rule => <li key={rule.id} className="space-y-1 p-3 text-sm">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {onSelect && <button type="button" className={`${linkButton} px-0`} onClick={() => onSelect(rule.symbol)}>{rule.name || rule.symbol} <span className="font-num text-xs">{rule.symbol}</span></button>}
            <p className="font-num break-words font-medium">{monitorCondition(rule)}</p>
            <span className={`${badge} ${evidenceColors.neutral}`}>{monitorStatusLabels[rule.status]}</span>
          </div>
          {rule.action_side !== 'ALERT' && <p className="text-xs text-zinc-600">触发时生成待确认提案。</p>}
          {rule.note && <p className="break-words text-xs text-zinc-600">{humanizeStatusText(rule.note)}</p>}
          <div className="flex flex-wrap gap-1">
            {rule.status !== 'TRIGGERED' && <>
              <button type="button" className={linkButton} disabled={busy} onClick={() => onEdit(rule)}>编辑</button>
              <button type="button" className={linkButton} disabled={busy} onClick={() => onToggle(rule)}>{rule.status === 'ACTIVE' ? '暂停' : '恢复'}</button>
            </>}
            <button type="button" className={`${linkButton} text-red-700 hover:bg-red-50`} disabled={busy} onClick={() => onDelete(rule)}>删除</button>
          </div>
        </li>)}
      </ul> : <p className="px-3 py-3 text-sm text-zinc-600">{loading ? '正在读取提醒规则…' : '暂无提醒规则。'}</p>}
    </div>
    {qmt && <div data-armed-protection className="scroll-mt-24 rounded-lg border border-zinc-200">
      <h4 className="rounded-t-lg border-b border-zinc-200 bg-slate-50 px-3 py-2.5 text-sm font-semibold">自动卖出授权</h4>
      {conditions.length ? <ul className="divide-y divide-zinc-200">
        {conditions.map(rule => {
          const expired = isExpired(rule)
          const open = rule.status === 'ARMED' || rule.status === 'PAUSED'
          const latest = intents.find(intent => intent.condition_id === rule.id)
          return <li className="space-y-2 p-3 text-sm" key={rule.id}>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              {onSelect && <button type="button" className={`${linkButton} px-0`} onClick={() => onSelect(rule.symbol)}>{rule.name || rule.symbol} <span className="font-num text-xs">{rule.symbol}</span></button>}
              <strong>{armedKindLabels[rule.rule_kind]}</strong>
              <span className={`${badge} ${open && !expired && !halted && rule.status === 'ARMED' ? evidenceColors.info : evidenceColors.neutral}`}>
                {open && expired ? '已到期' : rule.status === 'ARMED' ? halted ? '已授权 · 执行已暂停' : '已授权自动卖出' : armedStatusLabels[rule.status]}
              </span>
            </div>
            <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              <Metric label={rule.rule_kind === 'HARD_STOP_LOSS' ? '止损触发价' : '回撤阈值'} value={rule.rule_kind === 'HARD_STOP_LOSS' ? formatPrice(rule.trigger_price) : rule.trailing_pct ? `${rule.trailing_pct}%` : '—'} />
              <Metric label="数量上限" value={`${formatShares(rule.quantity_cap)} 股`} />
              <Metric label="最低委托价" value={formatPrice(rule.min_price_floor)} />
              <Metric label="授权到期" value={fmtChinaTime(rule.expires_at)} />
              {rule.high_watermark && <Metric label="最高价记录" value={formatPrice(rule.high_watermark)} />}
              {rule.last_evaluated_at && <Metric label="最近检查" value={fmtChinaTime(rule.last_evaluated_at)} />}
            </dl>
            {rule.pause_reason && <p className="break-words text-xs text-amber-900">{armedPauseLabels[rule.pause_reason] ?? '规则状态待核对'}</p>}
            {latest && <p className="font-num break-words text-xs text-zinc-600">委托 #{latest.id} · {executionIntentLabels[latest.status]}{latest.broker_order_id && ` · 券商编号 ${latest.broker_order_id}`}</p>}
            <div className="flex flex-wrap gap-1">
              {rule.status === 'PAUSED' && !expired && <button type="button" className={linkButton} disabled={busy} onClick={() => onArmedChange(rule, 'resume')}>恢复保护</button>}
              {open && <button type="button" className={linkButton} disabled={busy} onClick={() => onArmedChange(rule, 'revoke')}>撤销授权</button>}
              {(rule.status === 'REVOKED' || rule.status === 'EXPIRED' || (open && expired)) && <button type="button" className={linkButton} disabled={busy} onClick={() => onRearm(rule)}>重新授权</button>}
            </div>
          </li>
        })}
      </ul> : <p className="px-3 py-3 text-sm text-zinc-600">{loading ? '正在读取卖出授权…' : '暂无自动卖出授权。'}</p>}
    </div>}
  </div>
}

function HoldingEditor({ holding, busy, onCancel, onSave }: {
  holding?: GuardianHolding
  busy: boolean
  onCancel: () => void
  onSave: (values: GuardianHoldingEdit, symbol: string) => void
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const value = (key: string) => String(data.get(key) ?? '').trim()
    const quantity = (key: string) => value(key) ? Number(value(key)) : null
    const values: GuardianHoldingEdit = {
      quantity: quantity('quantity'), sellable: quantity('sellable'), avg_cost: value('avg_cost') || null,
      stop_loss_price: value('stop_loss_price') || null, take_profit_price: value('take_profit_price') || null,
    }
    if (holding) {
      for (const key of ['quantity', 'sellable', 'avg_cost', 'stop_loss_price', 'take_profit_price'] as const) {
        const original = holding[key]
        const edited = values[key]
        if (original == null ? edited == null : edited != null && Number(original) === Number(edited)) delete values[key]
      }
      if (Object.keys(values).length === 0) {
        onCancel()
        return
      }
    } else if (value('name')) {
      values.name = value('name')
    }
    onSave(values, value('symbol'))
  }

  return <form onSubmit={submit} className="space-y-3 border-b border-blue-100 bg-blue-50/60 p-3">
    <fieldset disabled={busy} className={`grid min-w-0 grid-cols-2 items-end gap-2 ${holding ? 'sm:grid-cols-3' : ''}`}>
      {!holding && <>
        <label className="min-w-0 text-xs font-medium">证券代码<input name="symbol" required maxLength={13} placeholder="600519" className={`font-num ${fieldClass}`} /></label>
        <label className="min-w-0 text-xs font-medium">证券简称<input name="name" maxLength={64} className={fieldClass} /></label>
      </>}
      {([
        ['quantity', '持仓股数', 1], ['sellable', '可卖股数', 1], ['avg_cost', '平均成本', 0.0001],
        ['stop_loss_price', '止损价', 0.0001], ['take_profit_price', '止盈价', 0.0001],
      ] as const).map(([key, label, step]) => <label className="min-w-0 text-xs font-medium" key={key}>{label}
        <input name={key} type="number" step={step} min={key === 'avg_cost' ? undefined : 0} required={!holding && key === 'quantity'}
          defaultValue={holding?.[key] ?? ''} className={`font-num min-w-0 ${fieldClass}`} />
      </label>)}
    </fieldset>
    <div className="flex flex-wrap justify-end gap-2">
      <button type="button" className={secondaryButton} disabled={busy} onClick={onCancel}>取消</button>
      <button type="submit" className={primaryButton} disabled={busy}>{busy ? '保存中…' : '保存持仓'}</button>
    </div>
  </form>
}
