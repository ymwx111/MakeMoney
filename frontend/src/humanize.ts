import type { EvidenceStatus, RiskEvidence } from './api/client'

const evidenceStatuses = {
  OK: { label: '已核查', tone: 'neutral', priority: 0 },
  PARTIAL: { label: '部分数据缺失', tone: 'info', priority: 2 },
  STALE: { label: '数据待更新', tone: 'warning', priority: 3 },
  RATE_LIMITED: { label: '来源暂时限流', tone: 'warning', priority: 4 },
  ERROR: { label: '获取失败', tone: 'warning', priority: 5 },
  UNSUPPORTED: { label: '来源暂未覆盖', tone: 'neutral', priority: 1 },
} as const satisfies Record<EvidenceStatus, { label: string; tone: string; priority: number }>

const domains: Record<RiskEvidence['domain'], string> = {
  DISCLOSURE: '公告', REDUCTION: '减持', UNLOCK: '解禁', FINANCIAL: '财务', FUND_FLOW: '资金流',
}

const sessionPhases = { PRE_MARKET: '盘前', INTRADAY: '盘中', POST_CLOSE: '盘后', CLOSED: '休市' } as const
const protectionStates = { plan: '仅计划价，未开提醒', reminder: '提醒已开，不会下单', armed: '已授权自动卖出' } as const

export const riskDomainLabel = (domain: RiskEvidence['domain']) => domains[domain]

export function riskEvidenceStatus(evidence: Pick<RiskEvidence, 'fetch_id' | 'status'>) {
  return evidence.fetch_id == null
    ? { label: '尚未核查', tone: 'neutral', priority: 0 } as const
    : evidenceStatuses[evidence.status]
}

export function coverageSummary(gaps: {
  total_unscanned: number
  total_failed: number
  stale_domains: readonly unknown[]
  partial_domains?: readonly unknown[]
}) {
  const parts: string[] = []
  if (gaps.total_unscanned > 0) parts.push(`${gaps.total_unscanned} 只股票有项目尚未核查`)
  if (gaps.total_failed > 0) parts.push(`${gaps.total_failed} 项暂未取得数据`)
  if (gaps.stale_domains.length > 0) parts.push(`${gaps.stale_domains.length} 项待更新`)
  if (gaps.partial_domains?.length) parts.push(`${gaps.partial_domains.length} 项数据待补齐`)
  return parts.join(' · ')
}

export function quoteFreshness(status?: EvidenceStatus | null) {
  if (status == null) return '暂无行情'
  if (status === 'OK') return '行情已更新'
  if (status === 'PARTIAL') return '行情时间待确认'
  if (status === 'STALE') return '行情待更新'
  if (status === 'ERROR') return '行情获取失败'
  return evidenceStatuses[status].label
}

export const sessionPhaseLabel = (phase: keyof typeof sessionPhases) => sessionPhases[phase]
export const protectionConsequenceLabel = (state: keyof typeof protectionStates) => protectionStates[state]

export function monitorHostLabel(status?: 'OK' | 'STALE' | 'ERROR') {
  if (status === 'OK') return '定时检查正常'
  if (status === 'STALE') return '定时检查延迟'
  if (status === 'ERROR') return '尚未收到定时检查记录'
  return '状态未知'
}

const statusText: Record<string, string> = {
  ...Object.fromEntries(Object.entries(evidenceStatuses).map(([status, value]) => [status, value.label])),
  ...domains,
  COMPLETE: '覆盖完整',
  UNKNOWN: '待确认',
}

const statusCodes = new RegExp(`\\b(?:${Object.keys(statusText).join('|')})\\b`, 'g')

export function humanizeStatusText(text: string) {
  return text.replace(statusCodes, code => statusText[code])
}

export function humanizeBriefing(text: string) {
  return humanizeStatusText(text.split('\n').map(line => line.includes('抓取证据 #') ? line : line.replace(
    /\*\*ERROR \/ UNKNOWN\*\* · 覆盖缺口（ERROR \/ UNKNOWN），请核查来源及数据时间/,
    '**尚未核查**',
  )).join('\n'))
}
