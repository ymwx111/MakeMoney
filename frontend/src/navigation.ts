import { Briefcase, LineChart, MessageCircle, Radar, Settings, ShieldCheck } from 'lucide-react'
import type { TeamArtifact } from './api/client'

export const NAV_ITEMS = [
  { id: 'assistant', label: '投资助手', icon: MessageCircle },
  { id: 'guardian-home', label: '我的持仓', icon: ShieldCheck },
  { id: 'monitor', label: '盯盘提醒', icon: Radar },
  { id: 'research-hub', label: '个股研究', icon: LineChart },
  { id: 'trade-desk', label: '账本与复盘', icon: Briefcase },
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
