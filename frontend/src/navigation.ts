import { Briefcase, FlaskConical, MessageCircle, Settings } from 'lucide-react'
import type { TeamArtifact } from './api/client'

export const NAV_ITEMS = [
  { id: 'assistant', label: '投研对话', icon: MessageCircle, placement: 'primary' },
  { id: 'trade-desk', label: '账本与复盘', icon: Briefcase, placement: 'primary' },
  { id: 'sandbox', label: '模拟与策略', icon: FlaskConical, placement: 'primary' },
  { id: 'settings', label: '系统设置', icon: Settings, placement: 'footer' },
] as const

export type WorkbenchTab = (typeof NAV_ITEMS)[number]['id']
export type MonitorTab = 'rules' | 'armed' | 'strategies'
export type ResearchTab = 'team' | 'stock'
export type TradeDeskTab = 'ledger' | 'journal' | 'backtest' | 'strategies' | 'paper'

export interface RouteIntent {
  tab: WorkbenchTab | 'guardian-home' | 'monitor' | 'research-hub'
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
