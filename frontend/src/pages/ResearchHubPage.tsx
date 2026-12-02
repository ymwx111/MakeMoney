import { LineChart, Users } from 'lucide-react'
import type { AccountSummary, WatchlistRow } from '../api/client'
import { tabClass } from '../components/workbenchStyles'
import type { ResearchTab, RouteNavigate } from '../navigation'
import { AgentTeamPage } from './AgentTeamPage'
import { StockLabPage } from './StockLabPage'

interface ResearchHubPageProps {
  active: boolean
  subTab: ResearchTab
  symbol: string
  accountId?: number
  watchlist: (Pick<WatchlistRow, 'symbol' | 'name'> & Partial<Pick<WatchlistRow, 'change_pct'>>)[]
  watchlistSymbols: Set<string>
  account?: AccountSummary
  onNavigate: RouteNavigate
  onChanged: () => Promise<void>
  onMonitorChanged: () => void
}

const subTabs = [
  { id: 'team', label: 'AI 投研团队', icon: Users },
  { id: 'stock', label: '个股深度排雷', icon: LineChart },
] as const

export function ResearchHubPage({
  active, subTab, symbol, accountId, watchlist, watchlistSymbols, account,
  onNavigate, onChanged, onMonitorChanged,
}: ResearchHubPageProps) {
  const openStock = (next: string) => onNavigate({
    tab: 'research-hub', researchSubTab: 'stock', symbol: next, accountId,
  })

  return (
    <section aria-label="AI 投研与个股排雷" className="min-w-0 space-y-3">
      <nav aria-label="投研工作区" className="flex flex-wrap gap-x-2 border-b border-zinc-200">
        {subTabs.map(({ id, label, icon: Icon }) => (
          <button key={id} type="button" aria-pressed={subTab === id}
            className={tabClass(subTab === id)}
            onClick={() => onNavigate({ tab: 'research-hub', researchSubTab: id })}>
            <span className="flex items-center gap-2"><Icon size={16} strokeWidth={1.5} aria-hidden="true" />{label}</span>
          </button>
        ))}
      </nav>
      <div hidden={subTab !== 'team'}>
        <AgentTeamPage active={active && subTab === 'team'} watchlistSymbols={watchlistSymbols}
          onOpenStock={openStock} onNavigate={onNavigate} onChanged={onChanged}
          accountScopedStockView={accountId !== undefined} />
      </div>
      {active && subTab === 'stock' && <StockLabPage symbol={symbol} watchlist={watchlist}
        watchlistSymbols={watchlistSymbols} account={account} guardianAccountId={accountId}
        onSelectSymbol={openStock} onChanged={onChanged} onMonitorChanged={onMonitorChanged} />}
    </section>
  )
}
