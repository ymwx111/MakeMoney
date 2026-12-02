import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ArrowUpRight, Bell, Check, Plus, Radar } from 'lucide-react'
import { api, fmtPct, formatProposalSource, pctClass, type MarketRadar, type MonitorRule, type TeamCard, type TradeProposal } from '../api/client'
import { RiskChecks } from './RiskChecks'
import { useToast } from './Toast'
import type { StrategyFocus } from '../pages/StrategyLabPage'
import { RadarSummary } from '../pages/DashboardPage'
import { executionLabels, formatMonitorRuleText, monitorCondition, monitorStatusLabels } from '../pages/MonitorPage'

interface TeamCardsProps {
  cards: TeamCard[]
  watchlistSymbols: Set<string>
  onOpenStock: (symbol: string) => void
  onNavigate: (tab: string, focus?: StrategyFocus) => void
  onChanged: () => void | Promise<void>
}

const buttonBase = 'inline-flex min-h-8 cursor-pointer items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default disabled:opacity-50'
const buttonClass = `${buttonBase} border-zinc-200 bg-white text-zinc-700 hover:bg-slate-50 hover:text-[#1D4ED8]`
const cardClass = 'min-w-0 space-y-3 rounded-xl border border-zinc-200 bg-white p-3.5 shadow-[0_1px_2px_rgba(15,23,42,0.04)]'

function numberText(value: number | null | undefined, digits = 2) {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '--'
}

function priceText(value: number | null | undefined) {
  return value && value > 0 ? `¥${numberText(value)}` : '--'
}

function Metrics({ items }: { items: { label: string; value: ReactNode; color?: string }[] }) {
  return (
    <dl className="grid grid-cols-2 gap-x-3 gap-y-2.5 border-t border-zinc-200 pt-3 min-[460px]:grid-cols-3">
      {items.map(({ label, value, color }) => (
        <div key={label} className="min-w-0">
          <dt className="text-xs text-zinc-500">{label}</dt>
          <dd className={`font-num mt-0.5 text-sm font-semibold ${color || 'text-zinc-900'}`}>{value}</dd>
        </div>
      ))}
    </dl>
  )
}

function WatchlistButton({ symbol, name, watchlistSymbols, onChanged }: {
  symbol: string
  name: string
} & Pick<TeamCardsProps, 'watchlistSymbols' | 'onChanged'>) {
  const [pending, setPending] = useState(false)
  const { showToast } = useToast()
  const added = watchlistSymbols.has(symbol)

  async function add() {
    if (added || pending) return
    setPending(true)
    try {
      await api.addWatchlist({ symbol, name })
      await onChanged()
      showToast(`已将 ${name || symbol} 加入自选`, 'success')
    } catch (err) {
      showToast(err instanceof Error ? err.message : '加入自选失败', 'error')
    } finally {
      setPending(false)
    }
  }

  return (
    <button type="button" className={added ? `${buttonBase} border-blue-100 bg-blue-50 text-[#1D4ED8] disabled:opacity-100` : buttonClass} disabled={added || pending} onClick={add}>
      {added ? <Check size={14} strokeWidth={1.5} aria-hidden="true" /> : <Plus size={14} strokeWidth={1.5} aria-hidden="true" />}
      {added ? '已在自选' : pending ? '加入中' : '加入自选'}
    </button>
  )
}

const proposalStatus: Record<TradeProposal['status'] | 'unavailable', string> = {
  PENDING: '待人工确认', CONFIRMED: '已确认执行', REJECTED: '已忽略', EXPIRED: '已过期', unavailable: '请前往交易台核验状态',
}

function TradeProposalCard({ proposal, onNavigate, onChanged }: {
  proposal: TradeProposal
  onNavigate: TeamCardsProps['onNavigate']
  onChanged: TeamCardsProps['onChanged']
}) {
  const [status, setStatus] = useState<TradeProposal['status'] | 'unavailable' | null>(
    proposal.status === 'PENDING' ? null : proposal.status,
  )
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const operation = useRef(false)
  const buy = proposal.side === 'BUY'

  useEffect(() => {
    if (proposal.status !== 'PENDING') return
    let current = true
    api.getTradesOverview().then(({ proposals }) => {
      if (current) setStatus(proposals.find((item) => item.id === proposal.id)?.status ?? 'unavailable')
    }).catch(() => {
      if (current) setStatus('unavailable')
    })
    return () => { current = false }
  }, [proposal.id, proposal.status])

  async function resolve(confirm: boolean) {
    if (operation.current || status !== 'PENDING' || (confirm && !proposal.risk_passed)) return
    operation.current = true
    setBusy(true)
    setError('')
    try {
      // Chat history stores the proposal as it was when first created.
      const { proposals } = await api.getTradesOverview()
      const latest = proposals.find((item) => item.id === proposal.id)
      setStatus(latest?.status ?? 'unavailable')
      if (!latest || latest.status !== 'PENDING') return
      if (confirm) {
        if (!latest.risk_passed) throw new Error('当前提案未通过风控')
        await api.confirmProposal(proposal.id, { note: '投研团队人工确认执行' })
      } else {
        await api.rejectProposal(proposal.id, '投研团队人工忽略')
      }
      setStatus(confirm ? 'CONFIRMED' : 'REJECTED')
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : '交易提案操作失败')
    } finally {
      operation.current = false
      setBusy(false)
    }
  }

  return (
    <section className={cardClass}>
      <div className="flex flex-wrap items-center gap-2">
        <span className={`rounded-md px-2 py-0.5 text-xs font-semibold ${buy ? 'ashare-up bg-red-50' : 'ashare-down bg-emerald-50'}`}>
          {buy ? '买入' : '卖出'}提案
        </span>
        <h3 className="text-sm font-semibold">{proposal.name} <span className="font-num text-xs text-zinc-500">{proposal.symbol}</span></h3>
        {proposal.source && <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-zinc-500">{formatProposalSource(proposal.source)}</span>}
      </div>
      <div className="font-num text-base font-semibold">{priceText(proposal.suggested_price)} × {numberText(proposal.suggested_quantity, 0)} 股</div>
      {proposal.rationale && <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-zinc-600">{formatMonitorRuleText(proposal.rationale)}</p>}
      <RiskChecks checks={proposal.risk_checks} />
      <div className="flex flex-wrap items-center gap-2">
        {(!status || status === 'PENDING') && (
          <>
            <button type="button" disabled={busy || status !== 'PENDING' || !proposal.risk_passed} onClick={() => void resolve(true)} className={`${buttonBase} border-[#1D4ED8] bg-[#1D4ED8] text-white hover:bg-[#1E40AF]`}>
              人工确认执行
            </button>
            <button type="button" disabled={busy || status !== 'PENDING'} onClick={() => void resolve(false)} className={`${buttonBase} border-red-200 bg-white text-red-700 hover:bg-red-50 hover:text-red-800`}>
              忽略
            </button>
          </>
        )}
        <span role="status" className={`text-xs ${status === 'PENDING' ? 'text-amber-700' : 'text-zinc-500'}`}>
          {busy ? '处理中' : status ? proposalStatus[status] : '核验提案状态中'}
        </span>
        {status === 'unavailable' && <button type="button" className={buttonClass} onClick={() => onNavigate('trade-desk')}>前往交易台</button>}
      </div>
      {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
    </section>
  )
}

export function TeamCards({ cards, watchlistSymbols, onOpenStock, onNavigate, onChanged }: TeamCardsProps) {
  if (cards.length === 0) return null

  return (
    <div className="space-y-2.5">
      {cards.map(({ type, data, title }, index) => {
        const key = `${type}-${data.id ?? data.run_id ?? index}`
        switch (type) {
          case 'stock_snapshot': {
            const change = data.price > 0 ? data.change_pct : null
            const trendColor = /多/.test(data.trend) ? 'ashare-up bg-red-50' : /空|弱/.test(data.trend) ? 'ashare-down bg-emerald-50' : 'bg-slate-100 text-zinc-600'
            return (
              <section key={key} className={cardClass}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold">{data.name || title} <span className="font-num text-xs text-zinc-500">{data.symbol}</span></h3>
                  {data.trend && <span className={`rounded-md px-2 py-0.5 text-xs font-medium ${trendColor}`}>{data.trend}</span>}
                </div>
                <div className="font-num flex flex-wrap items-baseline gap-2.5 text-xl font-semibold">
                  {priceText(data.price)} <span className={`text-sm ${pctClass(change)}`}>{fmtPct(change)}</span>
                </div>
                <Metrics items={[
                  { label: 'PE(TTM)', value: numberText(data.pe_ttm) }, { label: 'PB', value: numberText(data.pb) },
                  { label: 'RSI(14)', value: numberText(data.rsi14, 1) }, { label: 'MACD', value: data.macd_signal ?? '--' },
                  { label: '20 日支撑', value: priceText(data.support_20d) }, { label: '20 日阻力', value: priceText(data.resistance_20d) },
                ]} />
                <div className="flex flex-wrap items-start gap-2">
                  <button type="button" className={buttonClass} onClick={() => onOpenStock(data.symbol)}>
                    打开 K 线投研室 <ArrowUpRight size={14} strokeWidth={1.5} aria-hidden="true" />
                  </button>
                  <WatchlistButton symbol={data.symbol} name={data.name} watchlistSymbols={watchlistSymbols} onChanged={onChanged} />
                </div>
              </section>
            )
          }
          case 'screener_result': {
            const picks: { symbol: string; name: string; price: number; ai_score: number; reason: string }[] = data.picks ?? []
            return (
              <section key={key} className={cardClass}>
                <h3 className="text-sm font-semibold">{data.preset_name || title}</h3>
                {picks.length === 0 ? <p className="text-sm text-zinc-500">本轮暂无入选标的</p> : (
                  <ul className="divide-y divide-zinc-200 border-t border-zinc-200">
                    {picks.map((pick) => (
                      <li key={pick.symbol} className="flex flex-wrap items-start justify-between gap-2 py-2.5 last:pb-0">
                        <div className="min-w-0 flex-[1_1_12rem] space-y-1">
                          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm">
                            <strong>{pick.name}</strong>
                            <span className="font-num text-xs text-zinc-500">{pick.symbol}</span>
                            <span className="font-num">{priceText(pick.price)}</span>
                            <span className="text-xs text-zinc-600">AI 评分 <strong className="font-num">{numberText(pick.ai_score, 0)}</strong></span>
                          </div>
                          <p className="break-words text-xs leading-relaxed text-zinc-600">{pick.reason}</p>
                        </div>
                        <div className="flex max-w-full flex-wrap items-start gap-1.5">
                          <button type="button" className={buttonClass} onClick={() => onOpenStock(pick.symbol)}>投研</button>
                          <WatchlistButton symbol={pick.symbol} name={pick.name} watchlistSymbols={watchlistSymbols} onChanged={onChanged} />
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            )
          }
          case 'backtest_run': {
            const drawdown = data.max_drawdown_pct
            return (
              <section key={key} className={cardClass}>
                <div>
                  <h3 className="text-sm font-semibold">{data.strategy_name || title}</h3>
                  <p className="mt-1 flex flex-wrap gap-x-2 text-xs text-zinc-500">
                    {data.stock_name} <span className="font-num">{data.symbol}</span>
                    <span className="font-num">{data.start_date} — {data.end_date}</span>
                  </p>
                </div>
                <Metrics items={[
                  { label: '策略总收益', value: fmtPct(data.total_return_pct), color: pctClass(data.total_return_pct) },
                  { label: '标的基准收益', value: fmtPct(data.benchmark_return_pct), color: pctClass(data.benchmark_return_pct) },
                  { label: '最大回撤', value: Number.isFinite(drawdown) ? `-${Math.abs(drawdown).toFixed(2)}%` : '--', color: 'ashare-down' },
                  { label: 'Sharpe', value: numberText(data.sharpe_ratio) },
                  { label: '胜率', value: fmtPct(data.win_rate_pct, false) },
                  { label: '成交笔数', value: numberText(data.total_trades, 0) },
                ]} />
                <button type="button" className={buttonClass} onClick={() => onNavigate('strategy-lab', {
                  runId: data.run_id, symbol: data.symbol, stockName: data.stock_name, strategyId: data.strategy_id,
                })}>
                  前往策略实验室 <ArrowUpRight size={14} strokeWidth={1.5} aria-hidden="true" />
                </button>
              </section>
            )
          }
          case 'monitor_rule': {
            const rule = data as MonitorRule
            return (
              <section key={key} className={cardClass}>
                <h3 className="flex flex-wrap items-center gap-1.5 text-sm font-semibold">
                  <Bell size={15} strokeWidth={1.5} className="text-[#1D4ED8]" aria-hidden="true" />
                  {rule.name || rule.symbol} <span className="font-num text-xs text-zinc-500">{rule.symbol}</span>
                </h3>
                <p className="font-num text-sm text-zinc-700">{monitorCondition(rule)}</p>
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="rounded-md bg-slate-100 px-2 py-1 text-zinc-700">{executionLabels[rule.execution_mode]}</span>
                  <span className="rounded-md bg-blue-50 px-2 py-1 text-[#1D4ED8]">{monitorStatusLabels[rule.status]}</span>
                  <button type="button" className={buttonClass} onClick={() => onNavigate('monitor')}>
                    前往盯盘与条件单 <ArrowUpRight size={14} strokeWidth={1.5} aria-hidden="true" />
                  </button>
                </div>
              </section>
            )
          }
          case 'market_radar':
            return (
              <section key={key} className={cardClass}>
                <h3 className="flex items-center gap-1.5 text-sm font-semibold"><Radar size={15} strokeWidth={1.5} className="text-[#1D4ED8]" aria-hidden="true" /> {title}</h3>
                <RadarSummary radar={data as MarketRadar} />
              </section>
            )
          case 'trade_proposal':
            return <TradeProposalCard key={key} proposal={data as TradeProposal} onNavigate={onNavigate} onChanged={onChanged} />
          default:
            return <div key={key} className={`${cardClass} text-sm text-zinc-600`}>{title}</div>
        }
      })}
    </div>
  )
}
