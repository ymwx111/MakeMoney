import { useEffect, useState } from 'react'
import {
  LayoutDashboard,
  LineChart,
  Filter,
  FlaskConical,
  Briefcase,
  Settings,
  TrendingUp,
} from 'lucide-react'
import { api, type DashboardData } from './api/client'
import { DashboardPage } from './pages/DashboardPage'
import { StockLabPage } from './pages/StockLabPage'
import { ScreenerPage } from './pages/ScreenerPage'
import { StrategyLabPage } from './pages/StrategyLabPage'
import { TradeDeskPage } from './pages/TradeDeskPage'
import { SettingsPage } from './pages/SettingsPage'

const NAV_ITEMS = [
  { id: 'dashboard', label: '今日驾驶舱', icon: LayoutDashboard },
  { id: 'stock-lab', label: '个股 AI 投研室', icon: LineChart },
  { id: 'screener', label: '智能选股推荐', icon: Filter },
  { id: 'strategy-lab', label: '策略实验室', icon: FlaskConical },
  { id: 'trade-desk', label: '交易信号与账本', icon: Briefcase },
  { id: 'settings', label: '系统设置', icon: Settings },
]

export default function App() {
  const [activeTab, setActiveTab] = useState('dashboard')
  const [selectedSymbol, setSelectedSymbol] = useState('600519')
  const [dashboard, setDashboard] = useState<DashboardData | null>(null)
  const [loadingDash, setLoadingDash] = useState(true)

  const refreshDashboard = async () => {
    setLoadingDash(true)
    try {
      const data = await api.getDashboard()
      setDashboard(data)
    } catch (err) {
      console.error('Failed to load dashboard:', err)
    } finally {
      setLoadingDash(false)
    }
  }

  useEffect(() => {
    refreshDashboard()
  }, [])

  const openStock = (symbol: string) => {
    setSelectedSymbol(symbol)
    setActiveTab('stock-lab')
  }

  const pendingCount = dashboard?.pending_proposals?.length || 0

  return (
    <div className="flex min-h-[100dvh] bg-[#F8FAFC] text-[#18181B]">
      {/* Persistent Left Sidebar (224px) */}
      <aside className="hidden w-56 shrink-0 flex-col border-r border-zinc-200 bg-white md:flex">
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
            return (
              <button
                key={item.id}
                onClick={() => setActiveTab(item.id)}
                className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-sm font-medium transition ${
                  active
                    ? 'bg-blue-50 text-[#1D4ED8]'
                    : 'text-zinc-600 hover:bg-slate-50 hover:text-zinc-900'
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="h-4 w-4" />
                  {item.label}
                </span>
                {item.id === 'trade-desk' && pendingCount > 0 && (
                  <span className="font-num rounded-full bg-red-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                    {pendingCount}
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
        <header className="sticky top-0 z-10 flex h-14 items-center justify-between border-b border-zinc-200 bg-white/95 px-6 backdrop-blur">
          <div className="flex items-center gap-2 md:hidden">
            <span className="font-bold text-zinc-900">MakeMoney</span>
            <select
              value={activeTab}
              onChange={(e) => setActiveTab(e.target.value)}
              className="rounded-lg border border-zinc-200 bg-white px-2 py-1 text-xs"
            >
              {NAV_ITEMS.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.label}
                </option>
              ))}
            </select>
          </div>
          <div className="hidden text-xs text-zinc-500 md:block">
            免费数据源：AKShare + BaoStock（本地缓存） · 执行模式：人工确认下单（T+1 合规）
          </div>
          <div className="flex items-center gap-3 text-xs">
            <span className="rounded-md border border-zinc-200 bg-slate-50 px-2.5 py-1 text-zinc-600">
              红涨绿跌 · 沪深A股
            </span>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 p-6">
          {activeTab === 'dashboard' && (
            <DashboardPage
              data={dashboard}
              loading={loadingDash}
              onRefresh={refreshDashboard}
              onOpenStock={openStock}
              onNavigate={setActiveTab}
            />
          )}
          {activeTab === 'stock-lab' && (
            <StockLabPage
              symbol={selectedSymbol}
              onSelectSymbol={setSelectedSymbol}
              onChanged={refreshDashboard}
            />
          )}
          {activeTab === 'screener' && (
            <ScreenerPage onOpenStock={openStock} onChanged={refreshDashboard} />
          )}
          {activeTab === 'strategy-lab' && <StrategyLabPage />}
          {activeTab === 'trade-desk' && <TradeDeskPage onChanged={refreshDashboard} />}
          {activeTab === 'settings' && <SettingsPage onSaved={refreshDashboard} />}
        </main>
      </div>
    </div>
  )
}
