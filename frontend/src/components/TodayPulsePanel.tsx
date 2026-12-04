import { useEffect, useRef, useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { api, type GuardianTodayResponse, type TodayEventItem } from '../api/client'
import { humanizeStatusText, riskDomainLabel, riskEvidenceStatus } from '../humanize'

type TodayHolding = GuardianTodayResponse['holdings'][number]

function failureMessage(error: unknown, fallback: string) {
  return error instanceof Error ? humanizeStatusText(error.message) : fallback
}

export function useTodayEvents(today: GuardianTodayResponse | undefined, onRefresh: () => void | Promise<void>) {
  const [dismissals, setDismissals] = useState<{ key: string; snapshot: GuardianTodayResponse; pending: boolean }[]>([])
  const [dismissError, setDismissError] = useState<{ accountId?: number; message: string }>()
  const inFlight = useRef(new Set<string>())
  const accountId = today?.account?.id
  const events = (today?.events ?? []).filter(event => !dismissals.some(dismissal =>
    dismissal.key === event.item_key && (dismissal.snapshot === today || (dismissal.pending && dismissal.snapshot.account?.id === accountId))))
  const dismissedCount = today ? today.dismissed_count + today.events.length - events.length : 0

  useEffect(() => {
    setDismissals(rows => rows.filter(row => row.pending || row.snapshot === today))
  }, [today])

  async function dismiss(item: TodayEventItem, action: 'ACK' | 'SNOOZE_CLOSE') {
    const requestKey = `${accountId ?? 'default'}:${item.item_key}`
    if (!today || inFlight.current.has(requestKey)) return
    inFlight.current.add(requestKey)
    const dismissal = { key: item.item_key, snapshot: today, pending: true }
    setDismissals(rows => [...rows, dismissal])
    setDismissError(undefined)
    try {
      await api.ackTodayItem({ account_id: accountId, item_key: item.item_key, action })
    } catch (failure) {
      setDismissals(rows => rows.filter(row => row !== dismissal))
      setDismissError({ accountId, message: failureMessage(failure, '暂时无法处理这条事项，请重试。') })
      inFlight.current.delete(requestKey)
      return
    }
    try {
      await onRefresh()
    } finally {
      setDismissals(rows => rows.map(row => row === dismissal ? { ...row, pending: false } : row))
      inFlight.current.delete(requestKey)
    }
  }

  return { events, dismissedCount, dismiss, dismissError: dismissError?.accountId === accountId ? dismissError?.message : undefined }
}

export function TodayHoldingRisk({ holding }: { holding: TodayHolding }) {
  const events = holding.risk.flatMap(domain => domain.events)
  const checked = holding.risk.filter(domain => domain.fetch_id != null && domain.status === 'OK').length
  const announcements = holding.risk.find(domain => domain.domain === 'DISCLOSURE')?.events.length ?? 0
  const summary = checked ? `${checked} 项已核查` : holding.risk.some(domain => domain.fetch_id != null) ? '核查结果待确认' : '尚未核查'
  return <details className="research-block today-holding-risk">
    <summary><strong>持仓风险</strong><span className="font-num"> · {summary}{announcements > 0 && ` · ${announcements} 条公告`}</span><ChevronDown size={16} aria-hidden="true" /></summary>
    <ul className="today-risk-badges">{holding.risk.map(domain => {
      const status = riskEvidenceStatus(domain)
      return <li key={domain.domain} data-tone={status.tone}>{riskDomainLabel(domain.domain)} · {status.label}</li>
    })}</ul>
    {events.length > 0 && <ul className="today-risk-events">{events.map(event => <li key={event.id}>
      {event.source_url && /^https?:\/\//i.test(event.source_url) ? <a href={event.source_url} target="_blank" rel="noreferrer">{humanizeStatusText(event.title)}</a> : humanizeStatusText(event.title)}
      <time className="font-num" dateTime={event.event_date}>{event.event_date}</time>
    </li>)}</ul>}
  </details>
}
