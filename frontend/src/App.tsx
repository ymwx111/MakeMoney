import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from 'react'
import { ShieldAlert, TrendingUp } from 'lucide-react'
import { api, type ExecutionStatus, type GuardianAccount, type GuardianOverview, type MonitorStatus, type WatchlistRow } from './api/client'
import { StockQuickLookup } from './components/StockQuickLookup'
import { ToastProvider } from './components/Toast'
import { NAV_ITEMS, type RouteNavigate, type WorkbenchTab, type MonitorTab, type TradeDeskTab } from './navigation'
import { GuardianHomePage } from './pages/GuardianHomePage'
import { MonitorPage } from './pages/MonitorPage'
import { AgentTeamPage } from './pages/AgentTeamPage'

const SettingsPage = lazy(() => import('./pages/SettingsPage').then(module => ({ default: module.SettingsPage })))
const TradeDeskPage = lazy(() => import('./pages/TradeDeskPage').then(module => ({ default: module.TradeDeskPage })))
const StockLabPage = lazy(() => import('./pages/StockLabPage').then(module => ({ default: module.StockLabPage })))

export default function App() {
  return <ToastProvider><Workbench /></ToastProvider>
}

function Workbench() {
  const [activeTab, setActiveTab] = useState<WorkbenchTab>('assistant')
  const [monitorSubTab, setMonitorSubTab] = useState<MonitorTab>('rules')
  const [tradeDeskSubTab, setTradeDeskSubTab] = useState<TradeDeskTab>('ledger')
  const [stockRequest, setStockRequest] = useState<{ symbol: string; name: string; nonce: number }>()
  const [accounts, setAccounts] = useState<GuardianAccount[]>([])
  const [accountsError, setAccountsError] = useState('')
  const [accountId, setAccountId] = useState<number>()
  const [watchlist, setWatchlist] = useState<Pick<WatchlistRow, 'symbol' | 'name'>[]>([])
  const [monitorStatus, setMonitorStatus] = useState<MonitorStatus | null>(null)
  const [monitorEnabled, setMonitorEnabled] = useState<boolean>()
  const [monitorHost, setMonitorHost] = useState<GuardianOverview['monitor_host']>()
  const [execution, setExecution] = useState<ExecutionStatus | null>(null)
  const [health, setHealth] = useState<'checking' | 'online' | 'offline'>('checking')
  const watchlistSymbols = useMemo(() => new Set(watchlist.map(row => row.symbol)), [watchlist])

  const refreshAccounts = useCallback(async (signal?: AbortSignal) => {
    try {
      const rows = (await api.getGuardianAccounts(signal)).filter(row => row.mode !== 'PAPER')
      if (signal?.aborted) return
      setAccounts(rows)
      setAccountId(previous => rows.some(row => row.id === previous) ? previous : rows[0]?.id)
      setAccountsError('')
    } catch (failure) {
      if (!signal?.aborted) setAccountsError(failure instanceof Error ? failure.message : '守护账户读取失败')
    }
  }, [])

  const refreshWatchlist = useCallback(async (signal?: AbortSignal) => {
    try {
      const { items } = await api.getWatchlist(signal)
      if (!signal?.aborted) setWatchlist(items)
    } catch {
      // Keep local navigation available when the watchlist request fails.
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
      // Retain a previously reported halt or unresolved order during a connection failure.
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

  const refreshStatus = useCallback(() => {
    void refreshMonitor()
    void refreshExecution()
  }, [refreshMonitor, refreshExecution])

  useEffect(() => {
    const request = new AbortController()
    void refreshAccounts(request.signal)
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

  const openStock = useCallback((symbol: string, name?: string) => {
    const label = name || watchlist.find(stock => stock.symbol === symbol)?.name || symbol
    setStockRequest(previous => ({ symbol, name: label, nonce: (previous?.nonce ?? 0) + 1 }))
    setActiveTab('assistant')
  }, [watchlist])

  const navigate: RouteNavigate = useCallback(intent => {
    if (intent.accountId != null) setAccountId(intent.accountId)
    if (intent.tab === 'research-hub' && intent.symbol) {
      openStock(intent.symbol)
      return
    }
    if (intent.monitorSubTab) setMonitorSubTab(intent.monitorSubTab)
    if (intent.tradeDeskSubTab) setTradeDeskSubTab(intent.tradeDeskSubTab)
    setActiveTab(intent.tab === 'research-hub' ? 'assistant' : intent.tab)
  }, [openStock])

  const unreadCount = monitorStatus?.unread_alerts_count ?? 0
  const heartbeatLabel = execution?.is_halted ? '执行熔断'
    : health === 'offline' ? '宿主离线'
    : health === 'checking' ? '检测宿主'
    : !execution || monitorEnabled == null || !monitorStatus ? '状态待核验'
    : monitorEnabled === false ? '宿主在线 · 哨兵关闭'
    : monitorHost?.status === 'STALE' ? '监控心跳陈旧'
    : monitorHost?.status === 'ERROR' ? '监控心跳待确认'
    : '宿主在线 · 哨兵可达'
  const warning = execution?.is_halted || health === 'offline' || !execution || monitorEnabled !== true || !monitorStatus || monitorHost?.status !== 'OK'
  const selectedNav = NAV_ITEMS.find(item => item.id === activeTab)
  const assistantActive = activeTab === 'assistant'
  const executionLink = (
    <button type="button" onClick={() => navigate({ tab: 'settings' })} title="查看宿主与实盘执行状态"
      className={`col-start-2 row-start-1 flex max-w-[42vw] cursor-pointer items-center gap-1.5 rounded-md border px-2 py-1.5 text-left text-xs md:max-w-none ${warning ? 'border-amber-200 bg-amber-50 text-amber-950' : 'border-zinc-200 bg-slate-50 text-zinc-700'}`}>
      {execution?.is_halted ? <ShieldAlert size={14} className="shrink-0" aria-hidden="true" /> : <span aria-hidden="true" className={`size-2 shrink-0 rounded-full ${warning ? 'bg-amber-600' : 'bg-[#1D4ED8]'}`} />}
      {heartbeatLabel}
    </button>
  )

  return (
    <div className="flex min-h-[100dvh] bg-[#F8FAFC] text-[#18181B]">
      {!assistantActive && <aside className="sticky top-0 hidden h-[100dvh] w-56 shrink-0 flex-col border-r border-zinc-200 bg-white md:flex">
        <div className="flex h-14 items-center gap-2.5 border-b border-zinc-200 px-5">
          <div className="flex size-7 items-center justify-center rounded-lg bg-[#1D4ED8] text-white"><TrendingUp size={16} aria-hidden="true" /></div>
          <div>
            <div className="text-sm font-bold tracking-tight">MakeMoney</div>
            <div className="text-xs text-zinc-600">个人持仓守护官</div>
          </div>
        </div>
        <nav aria-label="工作台导航" className="space-y-1 p-3">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => (
            <button key={id} onClick={() => navigate({ tab: id })} aria-current={activeTab === id ? 'page' : undefined}
              className={`flex min-h-11 w-full cursor-pointer items-center justify-between gap-1 rounded-lg px-3 py-2 text-left text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[#1D4ED8] ${activeTab === id ? 'bg-blue-50 text-[#1D4ED8]' : 'text-zinc-700 hover:bg-slate-50'}`}>
              <span className="flex items-center gap-2.5"><Icon size={16} strokeWidth={1.5} className="shrink-0" aria-hidden="true" />{label}</span>
              {id === 'monitor' && unreadCount > 0 && <span className="font-num rounded-full bg-amber-100 px-1.5 text-xs text-amber-950"><span className="sr-only">未读预警 </span>{unreadCount}</span>}
            </button>
          ))}
        </nav>
      </aside>}

      <div className="flex min-w-0 flex-1 flex-col">
        <div hidden={!assistantActive}>
          <AgentTeamPage active={assistantActive} accounts={accounts} unreadAlerts={unreadCount} statusControl={executionLink}
            watchlistSymbols={watchlistSymbols} watchlistStocks={watchlist} stockRequest={stockRequest} onOpenStock={openStock}
            renderStockTools={(code, scopeId, name) => <Suspense fallback={<p role="status">正在打开个股工具…</p>}>
              <StockLabPage key={code} symbol={code} stockName={name} embedded watchlist={watchlist} watchlistSymbols={watchlistSymbols}
                account={undefined} guardianAccountId={scopeId} onSelectSymbol={openStock}
                onChanged={refreshWatchlist} onMonitorChanged={refreshStatus} />
            </Suspense>}
            onNavigate={navigate} onChanged={refreshWatchlist} onMonitorChanged={refreshStatus} onAccountsChanged={refreshAccounts} />
        </div>
        {!assistantActive && <header role="banner" className="sticky top-0 z-10 grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 gap-y-2 border-b border-zinc-200 bg-white px-3 py-2 sm:px-5 md:flex md:h-14 md:gap-4 md:py-0">
          <select value={activeTab} aria-label="工作台导航" onChange={event => navigate({ tab: event.target.value as WorkbenchTab })}
            className="min-h-9 w-full min-w-0 rounded-lg border border-zinc-200 bg-white px-2 text-sm font-medium focus-visible:outline-2 focus-visible:outline-[#1D4ED8] md:hidden">
            {NAV_ITEMS.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
          </select>
          <span className="hidden min-w-0 truncate text-sm font-medium text-zinc-600 md:block">{selectedNav?.label}</span>
          <div role="search" aria-label="A 股快查" className="col-span-2 row-start-2 min-w-0 md:ml-auto md:w-72">
            <StockQuickLookup onSelect={stock => openStock(stock.symbol, stock.name)} />
          </div>
          {executionLink}
        </header>}

        {!assistantActive && <main className="mx-auto w-full min-w-0 max-w-[1440px] flex-1 p-3 sm:p-5 md:p-6">
          {activeTab === 'guardian-home' && <GuardianHomePage key={accountId ?? 'default'} accounts={accounts} accountId={accountId} accountsError={accountsError}
            execution={execution} onAccountChange={setAccountId} onNavigate={navigate} onRefreshAccounts={refreshAccounts}
            onExecutionChanged={refreshStatus} onHostStatus={setMonitorHost} />}
          {activeTab === 'monitor' && <MonitorPage key={monitorSubTab} initialTab={monitorSubTab} status={monitorStatus} monitorHost={monitorHost}
            automationEnabled={monitorEnabled} onChanged={refreshStatus} onNavigate={navigate} />}
          {activeTab === 'trade-desk' && <Suspense fallback={<p role="status" className="text-sm text-zinc-600">正在打开账本…</p>}>
            <TradeDeskPage key={tradeDeskSubTab} initialTab={tradeDeskSubTab} accountId={accountId} onNavigate={navigate} onChanged={refreshWatchlist} />
          </Suspense>}
          {activeTab === 'settings' && <Suspense fallback={<p role="status" className="text-sm text-zinc-600">正在打开设置…</p>}>
            <SettingsPage onSaved={() => void refreshAutomation()} onExecutionChanged={refreshStatus} />
          </Suspense>}
        </main>}
      </div>
    </div>
  )
}
