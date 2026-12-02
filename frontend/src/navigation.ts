import { Briefcase, LineChart, Radar, Settings, ShieldCheck } from 'lucide-react'
import type { TeamArtifact } from './api/client'

export const NAV_ITEMS = [
  { id: 'guardian-home', label: '持仓守护台', icon: ShieldCheck },
  { id: 'monitor', label: '盘中哨兵与条件单', icon: Radar },
  { id: 'research-hub', label: 'AI 投研与个股排雷', icon: LineChart },
  { id: 'trade-desk', label: '账本与纪律复盘', icon: Briefcase },
  { id: 'settings', label: '系统设置', icon: Settings },
] as const

export type WorkbenchTab = (typeof NAV_ITEMS)[number]['id']
export type MonitorTab = 'rules' | 'armed' | 'strategies'
export type ResearchTab = 'team' | 'stock'
export type TradeDeskTab = 'ledger' | 'journal' | 'paper'

export interface RouteIntent {
  tab: WorkbenchTab
  accountId?: number
  symbol?: string
  researchSubTab?: ResearchTab
  monitorSubTab?: MonitorTab
  tradeDeskSubTab?: TradeDeskTab
  artifact?: TeamArtifact
}

export type RouteNavigate = (intent: RouteIntent) => void

export interface StrategyFocus {
  runId?: number
  symbol?: string
  stockName?: string
  strategyId?: string
}
