import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  LayoutDashboard,
  LineChart,
  Filter,
  FlaskConical,
  Briefcase,
  Settings,
  TrendingUp,
  Users,
  Radar,
} from 'lucide-react'
import { api, type DashboardData, type MonitorStatus, type WatchlistRow } from './api/client'
import { ToastProvider } from './components/Toast'
import { AgentTeamPage } from './pages/AgentTeamPage'
import { DashboardPage } from './pages/DashboardPage'
import { MonitorPage } from './pages/MonitorPage'
import { StockLabPage } from './pages/StockLabPage'
import { ScreenerPage } from './pages/ScreenerPage'
import { StrategyLabPage, type StrategyFocus } from './pages/StrategyLabPage'
import { TradeDeskPage } from './pages/TradeDeskPage'
import { SettingsPage } from './pages/SettingsPage'

const NAV_ITEMS = [
  { id: 'agent-team', label: 'AI 投研团队', icon: Users },
  { id: 'dashboard', label: '今日驾驶舱', icon: LayoutDashboard },
  { id: 'monitor', label: '盘中盯盘与条件单', icon: Radar },
  { id: 'stock-lab', label: '个股 AI 投研室', icon: LineChart },
  { id: 'screener', label: '智能选股推荐', icon: Filter },
  { id: 'strategy-lab', label: '策略实验室', icon: FlaskConical },
  { id: 'trade-desk', label: '账本与复盘', icon: Briefcase },
  { id: 'settings', label: '系统设置', icon: Settings },
]

const emptyWatchlist: WatchlistRow[] = []

export default function App() {
  return <ToastProvider><Workbench /></ToastProvider>
}

function Workbench() {
  const [activeTab, setActiveTab] = useState('agent-team')
  const [strategyFocus, setStrategyFocus] = useState<StrategyFocus>()
  const [monitorTab, setMonitorTab] = useState<'rules' | 'strategies'>('rules')
  const [monitorStatus, setMonitorStatus] = useState<MonitorStatus | null>(null)
  const [monitorEnabled, setMonitorEnabled] = useState<boolean>()
  const [selectedSymbol, setSelectedSymbol] = useState('600519')
  const [dashboard, setDashboard] = useState<DashboardData | null>(null)
  const [loadingDash, setLoadingDash] = useState(true)
  const dashboardRequest = useRef(0)
  const monitorRequest = useRef<AbortController | null>(null)
  const watchlist = dashboard?.watchlist ?? emptyWatchlist
  const watchlistSymbols = useMemo(() => new Set(watchlist.map(({ symbol }) => symbol)), [watchlist])

  const refreshDashboard = useCallback(async () => {
    const request = ++dashboardRequest.current
    setLoadingDash(true)
    try {
      const data = await api.getDashboard()
      if (request === dashboardRequest.current) setDashboard(data)
    } catch (err) {
      if (request === dashboardRequest.current) console.error('Failed to load dashboard:', err)
    } finally {
      if (request === dashboardRequest.current) setLoadingDash(false)
    }
  }, [])

  useEffect(() => {
    void refreshDashboard()
    return () => { dashboardRequest.current++ }
  }, [refreshDashboard])

  const refreshMonitorStatus = useCallback(async () => {
    monitorRequest.current?.abort()
    const request = new AbortController()
    monitorRequest.current = request
    try {
      const status = await api.getMonitorStatus(request.signal)
      if (!request.signal.aborted) setMonitorStatus(status)
    } catch {
      // Keep the last confirmed count and retry on the next poll.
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

  useEffect(() => { void refreshAutomation() }, [refreshAutomation])
  useEffect(() => {
    void refreshMonitorStatus()
    const timer = window.setInterval(refreshMonitorStatus, (monitorStatus?.interval_seconds ?? 15) * 1000)
    return () => {
      window.clearInterval(timer)
      monitorRequest.current?.abort()
    }
  }, [refreshMonitorStatus, monitorStatus?.interval_seconds])

  const openStock = (symbol: string) => {
    setSelectedSymbol(symbol)
    setActiveTab('stock-lab')
  }

  const navigate = (tab: string, focus?: StrategyFocus) => {
    if (tab === 'strategy-lab') setStrategyFocus(focus)
    if (tab === 'monitor') setMonitorTab('rules')
    setActiveTab(tab)
  }

  const pendingCount = dashboard?.pending_proposals?.length || 0
  const unreadCount = monitorStatus?.unread_alerts_count ?? 0

  return (
    <div className="flex min-h-[100dvh] bg-[#F8FAFC] text-[#18181B]">
      {/* Persistent Left Sidebar (224px) */}
      <aside className="sticky top-0 hidden h-[100dvh] w-56 shrink-0 flex-col overflow-y-auto border-r border-zinc-200 bg-white md:flex">
        <div className="flex h-14 items-center gap-2.5 border-b border-zinc-200 px-5">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-[#1D4ED8] text-white">
            <TrendingUp className="h-4 w-4" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight text-zinc-900">MakeMoney</div>
            <div className="text-[10px] font-medium text-zinc-400">A股 AI 投研工作台</div>
          </div>
        </div>

        <nav className="flex-1 space-y-1 p-3">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon
            const active = activeTab === item.id
            const count = item.id === 'monitor' ? unreadCount : item.id === 'trade-desk' ? pendingCount : 0
            return (
              <button
                key={item.id}
                onClick={() => navigate(item.id)}
                aria-current={active ? 'page' : undefined}
                className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-sm font-medium transition ${
                  active
                    ? 'bg-blue-50 text-[#1D4ED8]'
                    : 'text-zinc-600 hover:bg-slate-50 hover:text-zinc-900'
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
                  {item.label}
                </span>
                {count > 0 && (
                  <span className="font-num rounded-full bg-red-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                    <span className="sr-only">{item.id === 'monitor' ? '未读预警 ' : '待确认提案 '}</span>{count}
                  </span>
                )}
              </button>
            )
          })}
        </nav>

        <div className="border-t border-zinc-200 p-4 text-xs text-zinc-500">
          <div className="flex items-center justify-between">
            <span>市场状态</span>
            <span className="rounded bg-slate-100 px-1.5 py-0.5 font-medium text-zinc-700">
              {dashboard?.market_session?.label || 'A股'}
            </span>
          </div>
          <div className="mt-2 flex items-center justify-between">
            <span>DeepSeek</span>
            <span
              className={`inline-flex items-center gap-1 font-medium ${
                dashboard?.llm_configured ? 'text-emerald-700' : 'text-amber-600'
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  dashboard?.llm_configured ? 'bg-emerald-500' : 'bg-amber-500'
                }`}
              />
              {dashboard?.llm_configured ? '已连接' : '规则预览'}
            </span>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Utility Header */}
        <header className="sticky top-0 z-10 flex h-14 items-center justify-between border-b border-zinc-200 bg-white/95 px-3 backdrop-blur sm:px-6">
          <div className="flex items-center gap-2 md:hidden">
            <span className="font-bold text-zinc-900">MakeMoney</span>
            <select
              value={activeTab}
              onChange={(e) => navigate(e.target.value)}
              aria-label="工作台导航"
              className="max-w-[48vw] rounded-lg border border-zinc-200 bg-white px-2 py-1 text-xs"
            >
              {NAV_ITEMS.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.label}{n.id === 'monitor' && unreadCount > 0 ? `（${unreadCount} 未读）` : ''}
                </option>
              ))}
            </select>
          </div>
          <div className="hidden text-xs text-zinc-500 md:block">
            A 股行情：AKShare / BaoStock / 腾讯财经 · 模拟交易遵循 T+1 与硬风控规则
          </div>
          <div className="flex items-center gap-3 text-xs">
            <span className="hidden rounded-md border border-zinc-200 bg-slate-50 px-2.5 py-1 text-zinc-600 min-[400px]:inline">
              红涨绿跌 · 沪深A股
            </span>
          </div>
        </header>

        <main className="mx-auto w-full min-w-0 max-w-[1280px] flex-1 p-3 sm:p-5 md:p-6">
          <div hidden={activeTab !== 'agent-team'}>
            <AgentTeamPage active={activeTab === 'agent-team'} watchlistSymbols={watchlistSymbols} onOpenStock={openStock} onNavigate={navigate} onChanged={refreshDashboard} />
          </div>
          {activeTab === 'dashboard' && (
            <DashboardPage
              data={dashboard}
              loading={loadingDash && !dashboard}
              onRefresh={refreshDashboard}
              onOpenStock={openStock}
              onNavigate={navigate}
            />
          )}
          {activeTab === 'monitor' && (
            <MonitorPage key={monitorTab} initialTab={monitorTab} status={monitorStatus} automationEnabled={monitorEnabled} onChanged={() => {
              void refreshMonitorStatus()
              void refreshDashboard()
            }} />
          )}
          {activeTab === 'stock-lab' && (
            <StockLabPage
              symbol={selectedSymbol}
              watchlist={watchlist}
              watchlistSymbols={watchlistSymbols}
              account={dashboard?.account}
              onSelectSymbol={setSelectedSymbol}
              onChanged={refreshDashboard}
              onMonitorChanged={refreshMonitorStatus}
            />
          )}
          {activeTab === 'screener' && (
            <ScreenerPage watchlistSymbols={watchlistSymbols} onOpenStock={openStock} onChanged={refreshDashboard} />
          )}
          {activeTab === 'strategy-lab' && <StrategyLabPage focus={strategyFocus} onOpenMonitor={() => {
            setMonitorTab('strategies')
            setActiveTab('monitor')
          }} />}
          {activeTab === 'trade-desk' && <TradeDeskPage onChanged={refreshDashboard} onOpenStock={openStock} onMonitorChanged={refreshMonitorStatus} />}
          {activeTab === 'settings' && <SettingsPage onSaved={() => {
            void refreshDashboard()
            void refreshAutomation()
          }} />}
        </main>
      </div>
    </div>
  )
}
