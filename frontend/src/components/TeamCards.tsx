import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ArrowUpRight, Bell, Check, Plus, Radar } from 'lucide-react'
import { api, fmtPct, formatProposalSource, pctClass, type MarketRadar, type MonitorRule, type TeamCard, type TradeProposal } from '../api/client'
import { executionLabels, formatMonitorRuleText, monitorCondition, monitorStatusLabels } from '../monitorFormat'
import type { RouteNavigate } from '../navigation'
import { MarkdownView } from './MarkdownView'
import { RadarSummary } from './RadarSummary'
import { RiskChecks } from './RiskChecks'
import { useToast } from './Toast'
import { WorkbenchDialog } from './WorkbenchDialog'
import { buttonBase, buttonClass, cardClass } from './workbenchStyles'

interface TeamCardActions {
  watchlistSymbols: Set<string>
  onOpenStock: (symbol: string) => void
  onNavigate: RouteNavigate
  onChanged: () => void | Promise<void>
}

interface TeamCardsProps extends TeamCardActions {
  cards: TeamCard[]
  onInspect?: (card: TeamCard) => void
}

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
  PENDING: '待人工确认', CONFIRMED: '已记入模拟账', REJECTED: '已忽略', EXPIRED: '已过期', unavailable: '请前往模拟账核验状态',
}

function TradeProposalCard({ proposal, onNavigate, onChanged, inspect }: {
  proposal: TradeProposal
  onNavigate: TeamCardsProps['onNavigate']
  onChanged: TeamCardsProps['onChanged']
  inspect?: ReactNode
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
        await api.confirmProposal(proposal.id, { note: '投研团队人工确认模拟成交' })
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
          模拟{buy ? '买入' : '卖出'}提案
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
              确认记入模拟账
            </button>
            <button type="button" disabled={busy || status !== 'PENDING'} onClick={() => void resolve(false)} className={`${buttonBase} border-red-200 bg-white text-red-700 hover:bg-red-50 hover:text-red-800`}>
              忽略
            </button>
          </>
        )}
        <span role="status" className={`text-xs ${status === 'PENDING' ? 'text-amber-700' : 'text-zinc-500'}`}>
          {busy ? '处理中' : status ? proposalStatus[status] : '核验提案状态中'}
        </span>
        <button type="button" className={buttonClass} onClick={() => onNavigate({ tab: 'trade-desk', tradeDeskSubTab: 'paper' })}>前往模拟账</button>
        {inspect}
      </div>
      {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
    </section>
  )
}

export function TeamCards({ cards, watchlistSymbols, onOpenStock, onNavigate, onChanged, onInspect }: TeamCardsProps) {
  if (cards.length === 0) return null

  return (
    <div className="space-y-2.5">
      {cards.map((card, index) => {
        const { type, title } = card
        const data = card.data ?? {}
        const key = `${type}-${index}`
        const inspect = onInspect && (
          <button type="button" className={buttonClass} onClick={() => onInspect(card)}>
            查看详情 <ArrowUpRight size={14} strokeWidth={1.5} aria-hidden="true" />
          </button>
        )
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
                  ...(!onInspect ? [{ label: '换手率', value: fmtPct(data.turnover_rate, false) }] : []),
                ]} />
                {!onInspect && Array.isArray(data.news_titles) && data.news_titles.length > 0 && (
                  <div className="space-y-1.5 border-t border-zinc-200 pt-3">
                    <h4 className="text-xs font-semibold text-zinc-700">快照新闻</h4>
                    <ul className="space-y-1.5 text-sm text-zinc-600">
                      {data.news_titles.map((headline: string, index: number) => <li key={index} className="break-words">{headline}</li>)}
                    </ul>
                  </div>
                )}
                <div className="flex flex-wrap items-start gap-2">
                  {data.symbol && (
                    <>
                      <button type="button" className={buttonClass} onClick={() => onOpenStock(data.symbol)}>
                        打开个股深度排雷 <ArrowUpRight size={14} strokeWidth={1.5} aria-hidden="true" />
                      </button>
                      <WatchlistButton symbol={data.symbol} name={data.name} watchlistSymbols={watchlistSymbols} onChanged={onChanged} />
                    </>
                  )}
                  {inspect}
                </div>
              </section>
            )
          }
          case 'screener_result': {
            const picks: { symbol: string; name: string; price: number; ai_score: number; reason: string; risk_note?: string }[] = Array.isArray(data.picks) ? data.picks : []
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
                          {!onInspect && pick.risk_note && <p className="break-words text-xs leading-relaxed text-amber-800">风险提示 · {pick.risk_note}</p>}
                        </div>
                        <div className="flex max-w-full flex-wrap items-start gap-1.5">
                          <button type="button" className={buttonClass} onClick={() => onOpenStock(pick.symbol)}>投研</button>
                          <WatchlistButton symbol={pick.symbol} name={pick.name} watchlistSymbols={watchlistSymbols} onChanged={onChanged} />
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
                {inspect}
              </section>
            )
          }
          case 'backtest_run': {
            const drawdown = data.max_drawdown_pct
            const runId = Number(data.run_id)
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
                  ...(!onInspect ? [{ label: '年化收益', value: fmtPct(data.annual_return_pct), color: pctClass(data.annual_return_pct) }] : []),
                ]} />
                {inspect}
                {!onInspect && Number.isSafeInteger(runId) && runId > 0 && <BacktestDetails runId={runId} />}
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
                {rule.rule_type && <p className="font-num text-sm text-zinc-700">{monitorCondition(rule)}</p>}
                {!onInspect && rule.note && <p className="break-words text-sm text-zinc-600">{rule.note}</p>}
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="rounded-md bg-slate-100 px-2 py-1 text-zinc-700">{executionLabels[rule.execution_mode]}</span>
                  <span className="rounded-md bg-blue-50 px-2 py-1 text-[#1D4ED8]">{monitorStatusLabels[rule.status]}</span>
                  <button type="button" className={buttonClass} onClick={() => onNavigate({ tab: 'monitor', monitorSubTab: 'rules' })}>
                    前往盘中哨兵 <ArrowUpRight size={14} strokeWidth={1.5} aria-hidden="true" />
                  </button>
                  {inspect}
                </div>
              </section>
            )
          }
          case 'market_radar':
            return (
              <section key={key} className={cardClass}>
                <h3 className="flex items-center gap-1.5 text-sm font-semibold"><Radar size={15} strokeWidth={1.5} className="text-[#1D4ED8]" aria-hidden="true" /> {title}</h3>
                <RadarSummary radar={data as MarketRadar} />
                {!onInspect && data.updated_at && <time className="font-num block text-xs text-zinc-500" dateTime={data.updated_at}>数据时间 {data.updated_at}</time>}
                {!onInspect && Array.isArray(data.bottom_sectors) && data.bottom_sectors.length > 0 && (
                  <ul aria-label="领跌板块" className="flex flex-wrap gap-1.5 text-xs">
                    {data.bottom_sectors.map((sector: { name: string; change_pct: number }, index: number) => (
                      <li key={index} className="rounded-full border border-zinc-200 bg-slate-50 px-2 py-1">
                        {sector.name} <strong className={`font-num ${pctClass(sector.change_pct)}`}>{fmtPct(sector.change_pct)}</strong>
                      </li>
                    ))}
                  </ul>
                )}
                {inspect}
              </section>
            )
          case 'trade_proposal':
            return <TradeProposalCard key={key} proposal={data as TradeProposal} onNavigate={onNavigate} onChanged={onChanged} inspect={inspect} />
          default:
            return <div key={key} className={`${cardClass} text-sm text-zinc-600`}>{title}</div>
        }
      })}
    </div>
  )
}

interface SavedBacktestRun {
  id: number
  initial_capital: number
  profit_loss_ratio: number
  ai_diagnosis: string
  trades: { date: string; side: 'BUY' | 'SELL'; price: number; quantity: number; pnl: number | null; reason: string }[]
}

function BacktestDetails({ runId }: { runId: number }) {
  const [run, setRun] = useState<SavedBacktestRun | null>()
  const [error, setError] = useState('')

  useEffect(() => {
    let current = true
    api.getBacktestRuns().then(({ items }) => {
      if (current) setRun(items.find((item) => item.id === runId) ?? null)
    }).catch(() => {
      if (current) setError('逐笔记录暂不可用，已展示会话中保存的回测结果。')
    })
    return () => { current = false }
  }, [runId])

  if (error) return <p role="status" className="text-xs text-zinc-600">{error}</p>
  if (run === undefined) return <p role="status" className="text-xs text-zinc-600">正在读取逐笔记录</p>
  if (!run) return <p className="text-xs text-zinc-600">这笔回测已超出近期记录范围，上方为会话留存结果。</p>

  return (
    <div className="space-y-3">
      <Metrics items={[
        { label: '初始本金', value: priceText(run.initial_capital) },
        { label: '盈亏比', value: numberText(run.profit_loss_ratio) },
      ]} />
      {run.ai_diagnosis && <div className="font-num"><MarkdownView text={run.ai_diagnosis} /></div>}
      {run.trades?.length ? (
        <div className="max-h-52 overflow-auto rounded-lg border border-zinc-200" tabIndex={0} role="region" aria-label="逐笔回测成交">
          <table className="w-full min-w-[28rem] text-left text-xs">
            <thead className="bg-slate-50 text-zinc-600">
              <tr>{['日期', '方向', '成交价', '股数', '平仓盈亏', '触发原因'].map((label) => <th key={label} scope="col" className="px-2 py-2">{label}</th>)}</tr>
            </thead>
            <tbody className="font-num divide-y divide-zinc-200">
              {run.trades.map((trade, index) => (
                <tr key={index}>
                  <td className="whitespace-nowrap px-2 py-2">{trade.date}</td>
                  <td className={`px-2 py-2 ${trade.side === 'BUY' ? 'ashare-up' : 'ashare-down'}`}>{trade.side === 'BUY' ? '买入' : '卖出'}</td>
                  <td className="px-2 py-2">{priceText(trade.price)}</td>
                  <td className="px-2 py-2">{numberText(trade.quantity, 0)}</td>
                  <td className={`px-2 py-2 ${pctClass(trade.pnl)}`}>{numberText(trade.pnl)}</td>
                  <td className="px-2 py-2">{trade.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="text-xs text-zinc-600">此区间暂无回测成交。</p>}
    </div>
  )
}

export function TeamArtifactDialog({ card, createdAt, onClose, ...actions }: TeamCardActions & {
  card: TeamCard
  createdAt?: string
  onClose: () => void
}) {
  return (
    <WorkbenchDialog title={card.title || '研究产物详情'} onClose={onClose} wide>
      {createdAt && <time className="font-num mb-3 block text-xs text-zinc-500" dateTime={createdAt}>
        留存时间 {new Date(createdAt).toLocaleString('zh-CN')}
      </time>}
      <TeamCards cards={[card]} {...actions}
        onOpenStock={(symbol) => { onClose(); actions.onOpenStock(symbol) }}
        onNavigate={(intent) => { onClose(); actions.onNavigate(intent) }} />
    </WorkbenchDialog>
  )
}
