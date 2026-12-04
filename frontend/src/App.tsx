import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { PanelLeft, PanelLeftClose, ShieldAlert, SquarePen, Trash2, TrendingUp } from 'lucide-react'
import { api, isCloudMode, type ExecutionStatus, type GuardianAccount, type GuardianTodayResponse, type LiveQuotesResponse, type MonitorStatus, type TeamSession, type WatchlistRow } from './api/client'
import { cloudApi } from './api/cloudStore'
import { marketClock, useTradingPoll } from './components/QuickPriceChart'
import { CreateAccountDialog } from './components/CreateAccountDialog'
import { StockQuickLookup } from './components/StockQuickLookup'
import { ToastProvider, useToast } from './components/Toast'
import { humanizeStatusText } from './humanize'
import { formatAlertMessage } from './monitorFormat'
import { NAV_ITEMS, type RouteIntent, type WorkbenchTab, type TradeDeskTab } from './navigation'
import { AgentTeamPage, type AgentTeamActions, type PortfolioRequest, type TeamSessionSidebarState } from './pages/AgentTeamPage'

const SettingsPage = lazy(() => import('./pages/SettingsPage').then(module => ({ default: module.SettingsPage })))
const TradeDeskPage = lazy(() => import('./pages/TradeDeskPage').then(module => ({ default: module.TradeDeskPage })))
const StockLabPage = lazy(() => import('./pages/StockLabPage').then(module => ({ default: module.StockLabPage })))

const settingsNav = NAV_ITEMS.find(item => item.placement === 'footer')!
const desktopLayout = '(min-width: 768px)'
const aShareCode = /^(?:60[0135]|68[89]|00[0123]|30[01]|[48]\d{2}|92\d)\d{3}$/

function markHoldings(today: GuardianTodayResponse, quotes: LiveQuotesResponse['quotes'], date: string): GuardianTodayResponse {
  const positionCost = ({ avg_cost, quantity }: GuardianTodayResponse['holdings'][number]) =>
    avg_cost == null || quantity == null ? null : Number(avg_cost) * quantity
  let updated = false
  const holdings = today.holdings.map(holding => {
    const tick = quotes[holding.symbol]
    if (!tick || tick.date !== date || (holding.quote_as_of && Date.parse(tick.as_of) < Date.parse(holding.quote_as_of))) return holding
    updated = true
    const { price, prev_close, change, change_pct, as_of } = tick
    const { quantity } = holding
    const cost = positionCost(holding)
    const market_value = quantity == null ? null : price * quantity
    const pnl = market_value == null || cost == null ? null : market_value - cost
    const changeAmount = prev_close != null && prev_close > 0 ? price - prev_close : change
    return { ...holding, current_price: price, current_change_pct: change_pct, market_value, pnl,
      pnl_pct: pnl != null && cost != null && cost > 0 ? pnl / cost * 100 : null,
      today_pnl: quantity != null && changeAmount != null ? changeAmount * quantity : null,
      quote_status: 'OK' as const, quote_as_of: as_of, quote: { price, change_pct, as_of, status: 'OK' as const } }
  })
  if (!updated) return today
  const sum = (amounts: (number | null)[]) => amounts.every((value): value is number => value != null)
    ? amounts.reduce((total, value) => total + value, 0) : null
  const { summary } = today
  const marketValue = sum(holdings.map(row => row.market_value))
  const cost = sum(holdings.map(positionCost))
  const pnl = marketValue != null && cost != null ? marketValue - cost : null
  const stamps = holdings.map(row => row.quote_as_of)
  const quoteAsOf = marketValue != null && stamps.every((stamp): stamp is string => Boolean(stamp))
    ? stamps.reduce((oldest, stamp) => Date.parse(stamp) < Date.parse(oldest) ? stamp : oldest) : null
  return { ...today, holdings, summary: { ...summary, total_market_value: marketValue, today_pnl: sum(holdings.map(row => row.today_pnl)),
    total_pnl: pnl, total_pnl_pct: pnl != null && cost != null && cost > 0 ? pnl / cost * 100 : null,
    total_assets: marketValue != null && summary.cash != null ? marketValue + summary.cash : null, quote_as_of: quoteAsOf } }
}

export default function App() {
  return <ToastProvider><Workbench /></ToastProvider>
}

function Workbench() {
  const { showToast } = useToast()
  const [activeTab, setActiveTab] = useState<WorkbenchTab>('assistant')
  const isSandbox = activeTab === 'sandbox'
  const [sidebarOpen, setSidebarOpen] = useState(() => window.matchMedia(desktopLayout).matches)
  const [sessionSidebar, setSessionSidebar] = useState<TeamSessionSidebarState>({ sessions: [], busy: true })
  const teamActionsRef = useRef<AgentTeamActions | null>(null)
  const [portfolioRequest, setPortfolioRequest] = useState<PortfolioRequest>()
  const [sandboxTab, setSandboxTab] = useState<TradeDeskTab>('backtest')
  const [tradeDeskSubTab, setTradeDeskSubTab] = useState<TradeDeskTab>('ledger')
  const [journalStock, setJournalStock] = useState<{ symbol: string; accountId?: number }>()
  const [stockRequest, setStockRequest] = useState<{ symbol: string; name: string; nonce: number }>()
  const [accounts, setAccounts] = useState<GuardianAccount[]>([])
  const [accountsError, setAccountsError] = useState('')
  const [accountId, setAccountId] = useState<number>()
  const [addAccountOpen, setAddAccountOpen] = useState(false)
  const [watchlist, setWatchlist] = useState<Pick<WatchlistRow, 'symbol' | 'name'>[]>()
  const [monitorStatus, setMonitorStatus] = useState<MonitorStatus | null>(null)
  const [monitorEnabled, setMonitorEnabled] = useState<boolean>()
  const [monitorHost, setMonitorHost] = useState<GuardianTodayResponse['monitor_host']>()
  const [execution, setExecution] = useState<ExecutionStatus | null>(null)
  const [health, setHealth] = useState<'checking' | 'online' | 'offline'>('checking')
  const [todaySnapshot, setTodaySnapshot] = useState<{ accountId?: number; data?: GuardianTodayResponse; error?: string }>()
  const [liveQuotes, setLiveQuotes] = useState<LiveQuotesResponse['quotes']>({})
  const todayRequest = useRef<AbortController>()
  const todayAccountId = useRef(accountId)
  const shownAlerts = useRef<{ accountId?: number; ids: Set<string> }>()
  todayAccountId.current = accountId
  const watchlistSymbols = useMemo(() => new Set(watchlist?.map(row => row.symbol)), [watchlist])
  const today = todaySnapshot?.accountId === accountId ? todaySnapshot?.data : undefined
  const todayError = todaySnapshot?.accountId === accountId ? todaySnapshot?.error : undefined
  const liveSymbolsKey = [...new Set([...(today?.holdings.map(row => row.symbol) ?? []), ...watchlistSymbols])]
    .filter(symbol => aShareCode.test(symbol)).sort().join(',')
  const liveSymbols = useMemo(() => new Set(liveSymbolsKey ? liveSymbolsKey.split(',') : []), [liveSymbolsKey])
  const pollLiveQuotes = useCallback(async (signal: AbortSignal) => {
    const symbols = [...liveSymbols]
    const requests = []
    for (let offset = 0; offset < symbols.length; offset += 50) {
      requests.push(api.getLiveQuotes(symbols.slice(offset, offset + 50), signal))
    }
    const batches = await Promise.allSettled(requests)
    if (signal.aborted) return
    const { date } = marketClock()
    const ticks = batches.flatMap(batch => batch.status === 'fulfilled' ? Object.values(batch.value.quotes) : [])
      .filter(tick => tick.date === date && tick.is_trading_time)
    if (ticks.length) setLiveQuotes(previous => {
      const next: LiveQuotesResponse['quotes'] = Object.fromEntries(Object.entries(previous)
        .filter(([symbol, tick]) => liveSymbols.has(symbol) && tick.date === date))
      for (const tick of ticks) if (!next[tick.symbol] || next[tick.symbol].as_of <= tick.as_of) next[tick.symbol] = tick
      return next
    })
  }, [liveSymbols])
  useTradingPoll(liveSymbols.size > 0, 3_000, pollLiveQuotes)
  const sessionDate = marketClock().date
  const liveToday = useMemo(() => today && markHoldings(today, liveQuotes, sessionDate), [today, liveQuotes, sessionDate])

  useEffect(() => {
    if (!today) return
    const scopeId = today.account?.id
    const previous = shownAlerts.current
    const incoming = today.events.filter(item => item.type === 'MONITOR_ALERT')
    const ids = new Set(incoming.map(item => item.item_key))
    if (!isSandbox && previous && previous.accountId === scopeId) {
      const unseen = incoming.filter(item => !previous.ids.has(item.item_key))
      if (unseen.length === 1) showToast(humanizeStatusText(formatAlertMessage(unseen[0].title)), 'info')
      if (unseen.length > 1) showToast(`有 ${unseen.length} 条新盯盘提醒，可在查股与盯盘查看。`, 'info')
    }
    shownAlerts.current = { accountId: scopeId, ids }
  }, [today, isSandbox, showToast])

  const refreshAccounts = useCallback(async (selectedId?: number, signal?: AbortSignal) => {
    try {
      const rows = (await api.getGuardianAccounts(signal)).filter(row => row.mode !== 'PAPER')
      if (signal?.aborted) return
      setAccounts(rows)
      setAccountId(previous => [selectedId, previous, rows[0]?.id].find(id => rows.some(row => row.id === id)))
      setAccountsError('')
    } catch {
      if (!signal?.aborted) setAccountsError('持仓账本暂时无法读取，请稍后重试。')
    }
  }, [])

  const refreshWatchlist = useCallback(async (signal?: AbortSignal) => {
    try {
      const { items } = await api.getWatchlist(signal)
      if (!signal?.aborted) setWatchlist(items)
    } catch {
      if (!signal?.aborted) setWatchlist(current => current ?? [])
    }
  }, [])

  const refreshMonitor = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await api.getMonitorStatus(signal)
      if (!signal?.aborted) setMonitorStatus(data)
    } catch {
      if (!signal?.aborted) setMonitorStatus(null)
    }
  }, [])

  const refreshExecution = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await api.getExecutionStatus(undefined, signal)
      if (!signal?.aborted) setExecution(data)
    } catch {
      // Retain a reported halt or unresolved order during a connection failure.
    }
  }, [])

  const refreshAutomation = useCallback(async () => {
    try {
      const settings = await api.getSettings()
      setMonitorEnabled(settings.monitor_enabled)
    } catch {
      setMonitorEnabled(undefined)
    }
  }, [])

  const refreshToday = useCallback(async () => {
    const accountId = todayAccountId.current
    todayRequest.current?.abort()
    const request = new AbortController()
    todayRequest.current = request
    try {
      const data = await api.getGuardianToday(accountId, request.signal)
      if (request.signal.aborted) return
      setTodaySnapshot({ accountId, data })
      setMonitorHost(data.monitor_host)
    } catch {
      if (request.signal.aborted) return
      setTodaySnapshot(previous => ({
        accountId,
        data: previous?.accountId === accountId ? previous?.data : undefined,
        error: '今日数据暂时无法更新，请重试。',
      }))
    } finally {
      if (todayRequest.current === request) todayRequest.current = undefined
    }
  }, [])

  const refreshStatus = useCallback(() => Promise.all([
    refreshMonitor(), refreshExecution(), refreshToday(),
  ]), [refreshMonitor, refreshExecution, refreshToday])

  const scanCloudMonitor = useCallback(async (signal: AbortSignal) => {
    const result = await cloudApi.scanMonitorNow(false, signal)
    if (!signal.aborted && !result.skipped && result.triggered_rules > 0) {
      await Promise.all([refreshToday(), refreshMonitor(signal)])
    }
  }, [refreshToday, refreshMonitor])
  useTradingPoll(isCloudMode && monitorEnabled === true && Boolean(monitorStatus?.active_rules_count), 15_000, scanCloudMonitor)

  useEffect(() => {
    const request = new AbortController()
    void refreshAccounts(undefined, request.signal)
    void refreshWatchlist(request.signal)
    void refreshAutomation()
    return () => request.abort()
  }, [refreshAccounts, refreshWatchlist, refreshAutomation])

  useEffect(() => {
    const request = new AbortController()
    async function poll() {
      try {
        const data = await api.getHealth(request.signal)
        if (!request.signal.aborted) setHealth(data.status === 'ok' ? 'online' : 'offline')
      } catch {
        if (!request.signal.aborted) setHealth('offline')
      }
      if (!request.signal.aborted) await Promise.all([refreshMonitor(request.signal), refreshExecution(request.signal)])
    }
    void poll()
    const timer = window.setInterval(poll, 15_000)
    return () => {
      request.abort()
      window.clearInterval(timer)
    }
  }, [refreshMonitor, refreshExecution])

  useEffect(() => {
    void refreshToday()
    const timer = window.setInterval(() => {
      if (!todayRequest.current) void refreshToday()
    }, 15_000)
    return () => {
      todayRequest.current?.abort()
      window.clearInterval(timer)
    }
  }, [accountId, refreshToday])

  const selectSavedAccount = useCallback(async (id?: number) => {
    await refreshAccounts(id)
    if (id == null || id === todayAccountId.current) await refreshToday()
  }, [refreshAccounts, refreshToday])

  const refreshAfterImport = useCallback(async () => {
    await Promise.all([refreshAccounts(), refreshToday()])
  }, [refreshAccounts, refreshToday])

  const openStock = useCallback((symbol: string, name?: string) => {
    const label = name || watchlist?.find(stock => stock.symbol === symbol)?.name || symbol
    setStockRequest(previous => ({ symbol, name: label, nonce: (previous?.nonce ?? 0) + 1 }))
    setActiveTab('assistant')
  }, [watchlist])

  const navigate = useCallback((intent: RouteIntent) => {
    const { tradeDeskSubTab: subTab } = intent
    const isSandboxSubTab = subTab === 'backtest' || subTab === 'paper' || subTab === 'strategies'
    if (intent.tab === 'sandbox' || (intent.tab === 'trade-desk' && isSandboxSubTab)) {
      if (isSandboxSubTab) setSandboxTab(subTab)
      setActiveTab('sandbox')
      return
    }
    if (intent.accountId != null) setAccountId(intent.accountId)
    if (intent.tab === 'trade-desk') {
      setTradeDeskSubTab(subTab ?? 'ledger')
      setJournalStock(subTab === 'journal' && intent.symbol ? { symbol: intent.symbol, accountId: intent.accountId } : undefined)
    }
    if (intent.tab === 'monitor' || intent.monitorSubTab) {
      setPortfolioRequest(previous => ({
        tab: intent.symbol ? 'holdings' : 'alerts',
        symbol: intent.symbol,
        protection: true,
        armed: intent.monitorSubTab === 'armed',
        nonce: (previous?.nonce ?? 0) + 1,
      }))
      setActiveTab('assistant')
      return
    }
    if (intent.tab === 'guardian-home') {
      setPortfolioRequest(previous => ({
        tab: 'holdings', symbol: intent.symbol, nonce: (previous?.nonce ?? 0) + 1,
      }))
      setActiveTab('assistant')
      return
    }
    if (intent.symbol && (intent.tab === 'research-hub' || intent.tab === 'assistant')) {
      openStock(intent.symbol)
      return
    }
    if (intent.tab === 'research-hub') {
      setActiveTab('assistant')
      return
    }
    setActiveTab(intent.tab)
  }, [openStock])

  function fromSidebar(tab: WorkbenchTab) {
    navigate({ tab })
    if (!window.matchMedia(desktopLayout).matches) setSidebarOpen(false)
  }
  function handleNewSession() {
    fromSidebar('assistant')
    teamActionsRef.current?.newSession()
  }
  function handleSelectSession(id: number) {
    fromSidebar('assistant')
    teamActionsRef.current?.selectSession(id)
  }
  function handleDeleteSession(session: TeamSession) {
    teamActionsRef.current?.requestDeleteSession(session)
  }
  const unknownCount = execution?.unresolved_unknown_count ?? today?.execution_alert.unresolved_unknown_count ?? 0
  const issueLabel = (execution?.is_halted ?? today?.execution_alert.is_halted) ? '实盘已暂停'
    : unknownCount > 0 ? `${unknownCount} 笔委托待核对`
    : health === 'offline' ? (isCloudMode ? '云端服务离线' : '本地服务离线')
    : monitorHost?.status === 'STALE' ? '盯盘状态已过时'
    : monitorHost?.status === 'ERROR' ? '盯盘未连接'
    : ''
  const assistantActive = activeTab === 'assistant'
  const selectedLabel = NAV_ITEMS.find(item => item.id === activeTab)?.label
  const headerTitle = assistantActive ? (sessionSidebar.activeTitle || '投研对话') : selectedLabel
  const sidebarItem = 'flex min-h-11 w-full cursor-pointer items-center gap-2.5 rounded-lg px-3 text-left text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[#1D4ED8] md:min-h-9'
  const itemTone = (selected: boolean) => selected ? 'bg-blue-50 text-[#1D4ED8]' : 'text-zinc-700 hover:bg-slate-50'

  return (
    <div className="grid min-h-[100dvh] content-start bg-[#F8FAFC] text-[#18181B] md:h-[100dvh] md:grid-cols-[auto_minmax(0,1fr)] md:grid-rows-[auto_minmax(0,1fr)]">
      <header className="sticky top-0 z-30 flex h-12 min-w-0 items-center gap-2 border-b border-[#E4E4E7] bg-white px-3 sm:px-5 md:static md:col-start-2 md:row-start-1 md:h-12 md:gap-4">
        <button type="button" aria-label={sidebarOpen ? '收起导航' : '展开导航'} aria-expanded={sidebarOpen} aria-controls="workbench-sidebar"
          onClick={() => setSidebarOpen(open => !open)}
          className={`flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-lg text-zinc-600 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-[#1D4ED8] ${sidebarOpen ? 'md:hidden' : ''}`}>
          <PanelLeft size={19} strokeWidth={1.5} aria-hidden="true" />
        </button>
        <h1 className="mr-auto min-w-0 truncate text-sm font-semibold text-zinc-900">{headerTitle}</h1>
        {Boolean(issueLabel) && <button type="button" onClick={() => navigate({ tab: 'settings' })} title="查看系统设置"
          className="inline-flex min-h-9 shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-lg border border-amber-200 bg-amber-50 px-2 py-1 text-xs font-medium text-amber-950 focus-visible:outline-2 focus-visible:outline-[#1D4ED8]">
          <ShieldAlert size={15} className="shrink-0" aria-hidden="true" /><span className={assistantActive ? 'font-num' : 'font-num max-sm:sr-only'}>{issueLabel}</span>
        </button>}
        {!assistantActive && <div className="w-[40vw] min-w-0 max-w-72 lg:max-w-80 [&_.sq-popup]:right-0 [&_.sq-popup]:left-auto">
          <StockQuickLookup onSelect={stock => openStock(stock.symbol, stock.name)} />
        </div>}
      </header>

      <aside id="workbench-sidebar" hidden={!sidebarOpen}
        className={sidebarOpen ? 'fixed inset-x-0 top-12 bottom-0 z-20 flex min-h-0 flex-col overflow-hidden bg-white md:static md:col-start-1 md:row-span-2 md:row-start-1 md:w-60 md:border-r md:border-[#E4E4E7]' : undefined}>
        <div className="hidden h-12 shrink-0 items-center justify-between border-b border-[#E4E4E7] px-4 md:flex">
          <div className="flex items-center gap-2.5">
            <div className="flex size-7 items-center justify-center rounded-lg bg-[#1D4ED8] text-white"><TrendingUp size={17} aria-hidden="true" /></div>
            <span className="text-sm font-bold tracking-tight">MakeMoney</span>
          </div>
          <button type="button" aria-label="收起导航" title="收起导航" onClick={() => setSidebarOpen(false)}
            className="flex size-8 cursor-pointer items-center justify-center rounded-md text-zinc-600 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-[#1D4ED8]">
            <PanelLeftClose size={17} strokeWidth={1.5} aria-hidden="true" />
          </button>
        </div>
        <div className="shrink-0 px-3 pt-3 pb-1.5">
          <button type="button" disabled={sessionSidebar.busy} onClick={handleNewSession}
            className="flex min-h-9 w-full cursor-pointer items-center justify-center gap-2 rounded-lg border border-blue-200 bg-blue-50/75 px-3 text-sm font-semibold text-[#1D4ED8] transition-colors hover:bg-blue-100/80 focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default disabled:opacity-50">
            <SquarePen size={15} strokeWidth={1.75} aria-hidden="true" />新建对话
          </button>
        </div>
        <nav aria-label="工作台导航" className="grid shrink-0 gap-1 px-3 pb-2 sm:max-md:grid-cols-3">
          {NAV_ITEMS.filter(item => item.placement === 'primary').map(({ id, label, icon: Icon }) => {
            const selected = activeTab === id
            return <button key={id} type="button" onClick={() => fromSidebar(id)} aria-current={selected ? 'page' : undefined}
              className={`${sidebarItem} ${itemTone(selected)}`}>
              <Icon size={17} strokeWidth={1.5} className="shrink-0" aria-hidden="true" />{label}
            </button>
          })}
        </nav>
        <section aria-label="最近对话" className="flex min-h-0 flex-1 flex-col border-t border-[#E4E4E7] pt-2">
          <div className="px-4 pb-1 text-[11px] font-semibold tracking-wide text-zinc-500">最近对话</div>
          <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-2 [scrollbar-width:thin]">
            {sessionSidebar.sessions.map(session => {
              const title = humanizeStatusText(session.title)
              const selected = assistantActive && session.id === sessionSidebar.activeSessionId
              return <div key={session.id} className="group flex items-center gap-1 rounded-lg">
                <button type="button" title={title} aria-current={selected ? 'true' : undefined} disabled={sessionSidebar.busy}
                  onClick={() => handleSelectSession(session.id)}
                  className={`min-w-0 flex-1 cursor-pointer truncate rounded-lg px-2.5 py-2 text-left text-[13px] transition-colors focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default ${selected ? 'bg-blue-50 font-medium text-[#1D4ED8]' : 'text-zinc-700 hover:bg-slate-100/80'}`}>
                  {title}
                </button>
                <button type="button" aria-label={`删除对话 ${title}`} title="删除对话" disabled={sessionSidebar.busy} onClick={() => handleDeleteSession(session)}
                  className="mr-1 flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-md text-zinc-400 opacity-0 transition-opacity hover:bg-red-50 hover:text-red-700 focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-[#1D4ED8] group-hover:opacity-100 group-focus-within:opacity-100 disabled:pointer-events-none disabled:opacity-30 max-md:opacity-100">
                  <Trash2 size={14} aria-hidden="true" />
                </button>
              </div>
            })}
            {!sessionSidebar.sessions.length && <p className="px-3 py-2 text-xs text-zinc-400">{sessionSidebar.busy ? '正在载入对话…' : '暂无历史对话'}</p>}
          </div>
        </section>
        <div className="shrink-0 border-t border-[#E4E4E7] p-3">
          <button type="button" aria-current={activeTab === 'settings' ? 'page' : undefined} onClick={() => fromSidebar(settingsNav.id)}
            className={`${sidebarItem} ${itemTone(activeTab === 'settings')}`}>
            <settingsNav.icon size={17} strokeWidth={1.5} aria-hidden="true" />{settingsNav.label}
          </button>
        </div>
      </aside>

      <div className={`flex min-h-0 min-w-0 flex-col md:col-start-2 md:row-start-2 md:overflow-y-auto ${sidebarOpen ? 'max-md:invisible' : ''}`}>
        <div hidden={!assistantActive} className={assistantActive ? 'flex min-h-0 min-w-0 flex-1 flex-col' : undefined}>
          <AgentTeamPage active={assistantActive} accounts={accounts} accountId={accountId} onAccountChange={setAccountId} today={today} liveToday={liveToday} todayError={todayError} onTodayChanged={refreshToday}
            actionsRef={teamActionsRef} onSessionsChange={setSessionSidebar}
            liveQuotes={liveQuotes} liveSymbols={liveSymbols}
            accountsError={accountsError} execution={execution} monitorStatus={monitorStatus} monitorEnabled={monitorEnabled}
            onOpenAddAccount={() => setAddAccountOpen(true)} onRefreshAccounts={refreshAccounts}
            onExecutionChanged={refreshStatus} portfolioRequest={portfolioRequest}
            watchlistSymbols={watchlistSymbols} watchlistStocks={watchlist} stockRequest={stockRequest} onOpenStock={openStock}
            renderStockTools={(code, scopeId, name) => <Suspense fallback={<p role="status">正在打开个股工具…</p>}>
              <StockLabPage key={code} symbol={code} stockName={name} embedded watchlist={watchlist ?? []} watchlistSymbols={watchlistSymbols}
                account={undefined} guardianAccountId={scopeId} onSelectSymbol={openStock}
                onChanged={refreshWatchlist} onMonitorChanged={refreshStatus} />
            </Suspense>}
            onNavigate={navigate} onChanged={refreshWatchlist} onAccountsChanged={selectSavedAccount} />
        </div>
        {!assistantActive && <main className="mx-auto w-full min-w-0 max-w-[1440px] flex-1 p-3 sm:p-5 md:p-6">
          {(activeTab === 'trade-desk' || activeTab === 'sandbox') && <Suspense fallback={<p role="status" className="text-sm text-zinc-600">正在打开{selectedLabel}…</p>}>
            <TradeDeskPage sandboxMode={isSandbox} accounts={accounts} accountsError={accountsError}
              tab={isSandbox ? sandboxTab : tradeDeskSubTab} onTabChange={isSandbox ? setSandboxTab : (tab) => {
                setJournalStock(undefined)
                setTradeDeskSubTab(tab)
              }}
              journalSymbol={journalStock?.accountId === accountId ? journalStock?.symbol : undefined}
              accountId={isSandbox ? undefined : accountId} onAccountChange={setAccountId}
              onAddAccount={() => setAddAccountOpen(true)}
              onNavigate={navigate} onChanged={refreshWatchlist} onImported={refreshAfterImport} />
          </Suspense>}
          {activeTab === 'settings' && <Suspense fallback={<p role="status" className="text-sm text-zinc-600">正在打开设置…</p>}>
            <SettingsPage today={today} todayError={todayError} health={health} execution={execution}
              onSaved={() => void refreshAutomation()} onExecutionChanged={refreshStatus} />
          </Suspense>}
        </main>}
      </div>
      <CreateAccountDialog open={addAccountOpen} accountsCount={accounts.length}
        onClose={() => setAddAccountOpen(false)} onCreated={added => selectSavedAccount(added.id)} />
    </div>
  )
}
