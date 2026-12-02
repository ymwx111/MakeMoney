import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowUpRight, BellPlus, Check, X, Info, Plus, RotateCcw, ShieldAlert, ShieldCheck, Sparkles, Trash2, Upload } from 'lucide-react'
import { api, fmtChinaTime, fmtPct, fmtYuan, formatProposalSource, pctClass, type AccountSummary, type JournalCategory, type JournalMemory, type RealHolding, type RiskCheckItem, type TradeProposal } from '../api/client'
import { MarkdownView } from '../components/MarkdownView'
import { RiskChecks } from '../components/RiskChecks'
import { StockSearchSelect, type SelectedStock } from '../components/StockSearchSelect'
import { useToast } from '../components/Toast'
import { fieldClass, formatMonitorRuleText, MonitorRuleDialog, primaryButton, secondaryButton, selectClass, tabClass, WorkbenchDialog } from './MonitorPage'

const tradeTabs = {
  paper: '虚拟模拟盘与信号',
  holdings: '我的实盘持仓（只看不下单）',
  journal: '交易纪律复盘与 AI 记忆',
} as const

export function TradeDeskPage({ onChanged, onOpenStock, onMonitorChanged }: {
  onChanged: () => void | Promise<void>
  onOpenStock: (symbol: string) => void
  onMonitorChanged: () => void
}) {
  const [tab, setTab] = useState<keyof typeof tradeTabs>('paper')

  return <div className="space-y-5">
    <h1 className="text-xl font-semibold tracking-tight">账本与复盘</h1>
    <div role="group" aria-label="账本与复盘分类" className="flex flex-wrap gap-1 border-b border-zinc-200">
      {(Object.keys(tradeTabs) as (keyof typeof tradeTabs)[]).map((key) => (
        <button key={key} type="button" aria-pressed={tab === key} className={tabClass(tab === key)} onClick={() => setTab(key)}>{tradeTabs[key]}</button>
      ))}
    </div>
    <div hidden={tab !== 'paper'}><PaperDesk onChanged={onChanged} /></div>
    {tab === 'holdings' && <HoldingsDesk onOpenStock={onOpenStock} onMonitorChanged={onMonitorChanged} />}
    {tab === 'journal' && <JournalDesk />}
  </div>
}

function PaperDesk({ onChanged }: { onChanged: () => void | Promise<void> }) {
  const { showToast } = useToast()
  const [account, setAccount] = useState<AccountSummary | null>(null)
  const [proposals, setProposals] = useState<TradeProposal[]>([])
  const [orders, setOrders] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [manualRisk, setManualRisk] = useState<RiskCheckItem[]>([])
  const [resetOpen, setResetOpen] = useState(false)
  const [resetError, setResetError] = useState('')

  // Manual simulated order form
  const [mSymbol, setMSymbol] = useState('600206')
  const [mName, setMName] = useState('有研新材')
  const [mSide, setMSide] = useState<'BUY' | 'SELL'>('BUY')
  const [mPrice, setMPrice] = useState('45.24')
  const [mQty, setMQty] = useState('100')
  const [mNote, setMNote] = useState('')

  const loadData = useCallback(async () => {
    try {
      const res = await api.getTradesOverview()
      setAccount(res.account)
      setProposals(res.proposals || [])
      setOrders(res.orders || [])
    } catch (error) {
      showToast(error instanceof Error ? error.message : '加载模拟交易账本失败', 'error')
    } finally {
      setLoading(false)
    }
  }, [showToast])

  useEffect(() => {
    void loadData()
  }, [loadData])

  const handleManualOrder = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setSubmitting(true)
    try {
      const res = await api.directTrade({
        symbol: mSymbol,
        name: mName,
        side: mSide,
        price: Number(mPrice),
        quantity: Number(mQty),
        rationale: mNote,
      })
      if (!res.executed) {
        setManualRisk(res.risk.checks)
        showToast('模拟下单被风控拦截，请查看表单内的校验结果。', 'error')
        return
      }
      setManualRisk([])
      setAccount(res.account)
      showToast('模拟订单已成交并记入账本', 'success')
      await Promise.all([loadData(), onChanged()])
    } catch (error) {
      showToast(error instanceof Error ? error.message : '提交模拟下单失败', 'error')
    } finally {
      setSubmitting(false)
    }
  }

  const handleConfirm = async (p: TradeProposal) => {
    setSubmitting(true)
    try {
      await api.confirmProposal(p.id, { note: '' })
      setProposals((items) => items.filter((item) => item.id !== p.id))
      showToast('提案已成交并记入模拟账本', 'success')
      await Promise.all([loadData(), onChanged()])
    } catch (error) {
      showToast(error instanceof Error ? error.message : '确认交易提案失败', 'error')
    } finally {
      setSubmitting(false)
    }
  }

  const handleReject = async (id: number) => {
    setSubmitting(true)
    try {
      await api.rejectProposal(id, '')
      setProposals((items) => items.filter((item) => item.id !== id))
      showToast('已忽略交易提案', 'success')
      await Promise.all([loadData(), onChanged()])
    } catch (error) {
      showToast(error instanceof Error ? error.message : '忽略交易提案失败', 'error')
    } finally {
      setSubmitting(false)
    }
  }

  const handleReset = async () => {
    setResetError('')
    setSubmitting(true)
    try {
      await api.resetAccount(500000)
      setResetOpen(false)
      setManualRisk([])
      showToast('模拟账本已重置', 'success')
      await Promise.all([loadData(), onChanged()])
    } catch (error) {
      setResetError(error instanceof Error ? error.message : '重置模拟账本失败')
    } finally {
      setSubmitting(false)
    }
  }

  const pending = proposals.filter((p) => p.status === 'PENDING')
  const orderAmount = Number(mPrice) * Number(mQty)
  const hasOrderAmount = Number.isFinite(orderAmount) && Number(mPrice) > 0 && Number(mQty) > 0
  const orderShare = hasOrderAmount && account && account.total_equity > 0
    ? `${(100 * orderAmount / account.total_equity).toFixed(1)}%`
    : '—'

  return (
    <div className="space-y-6">
      <div className="flex items-start gap-2.5 rounded-xl border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-slate-700">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-blue-700" aria-hidden="true" />
        <p><strong className="text-blue-900">虚拟模拟盘模式：</strong>当前所有交易均为本地模拟记账（初始资金 ¥500,000），不涉及真实资金；严格执行 A 股 T+1 与硬风控规则。</p>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold tracking-tight text-zinc-900">交易信号与模拟账本</h2>
          <p className="mt-0.5 text-sm text-zinc-500">
            AI 与策略提案通过风控后，需由你确认才会记入模拟账本。
          </p>
        </div>
        <button
          onClick={() => {
            setResetError('')
            setResetOpen(true)
          }}
          disabled={loading || submitting}
          className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs font-medium text-zinc-600 hover:bg-zinc-50 disabled:opacity-60"
        >
          <RotateCcw className="h-3.5 w-3.5" />
          重置模拟账本
        </button>
      </div>
      {resetOpen && <WorkbenchDialog title="重置模拟账本" busy={submitting} error={resetError} onClose={() => setResetOpen(false)}>
        <p className="text-sm text-zinc-700">此操作会清空模拟持仓与成交记录，并恢复 <span className="font-num">¥500,000</span> 初始资金。</p>
        <div className="mt-4 flex justify-end gap-2">
          <button type="button" className={secondaryButton} disabled={submitting} onClick={() => setResetOpen(false)}>取消</button>
          <button type="button" className={primaryButton} disabled={submitting} onClick={() => void handleReset()}>{submitting ? '重置中…' : '确认重置'}</button>
        </div>
      </WorkbenchDialog>}

      {/* Account Summary Row */}
      {account && (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
          {[
            { label: '账户总资产', val: `¥${account.total_equity.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}`, cls: 'text-zinc-900' },
            { label: '可用现金', val: `¥${account.cash.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}`, cls: 'text-zinc-900' },
            { label: '持仓市值', val: `¥${account.market_value.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}`, cls: 'text-zinc-900' },
            { label: '累计盈亏', val: `${account.total_pnl >= 0 ? '+' : ''}¥${account.total_pnl.toFixed(2)} (${fmtPct(account.total_pnl_pct)})`, cls: pctClass(account.total_pnl) },
            { label: '当前仓位', val: `${account.position_ratio_pct}%`, cls: 'text-[#1D4ED8]' },
          ].map((c) => (
            <div key={c.label} className="rounded-xl border border-zinc-200 bg-white p-4">
              <div className="text-xs text-zinc-400">{c.label}</div>
              <div className={`font-num mt-1.5 text-base font-semibold ${c.cls}`}>{c.val}</div>
            </div>
          ))}
        </div>
      )}

      {/* Pending Proposals + Manual Orders */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="rounded-xl border border-zinc-200 bg-white lg:col-span-7">
          <div className="flex items-center justify-between border-b border-zinc-200 px-5 py-3.5">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-[#1D4ED8]" />
              <h2 className="text-sm font-semibold text-zinc-900">待人工确认交易提案 ({pending.length})</h2>
            </div>
          </div>

          <div className="divide-y divide-zinc-100 p-5">
            {loading ? (
              <div className="py-8 text-center text-sm text-zinc-400">加载中...</div>
            ) : pending.length === 0 ? (
              <div className="py-10 text-center text-sm text-zinc-400">暂无待确认交易提案</div>
            ) : (
              pending.map((p) => (
                <div key={p.id} className="space-y-3 py-4 first:pt-0 last:pb-0">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        className={`rounded px-2 py-0.5 text-xs font-semibold ${
                          p.side === 'BUY' ? 'bg-red-50 text-red-700' : 'bg-emerald-50 text-emerald-700'
                        }`}
                      >
                        {p.side === 'BUY' ? '买入提案' : '卖出提案'}
                      </span>
                      <span className="font-semibold text-zinc-900">{p.name}</span>
                      <span className="font-num text-xs text-zinc-400">{p.symbol}</span>
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-zinc-500">{formatProposalSource(p.source)}</span>
                    </div>
                    <div className="font-num text-sm font-semibold text-zinc-900">
                      ¥{p.suggested_price.toFixed(2)} × {p.suggested_quantity} 股
                    </div>
                  </div>

                  <p className="text-xs leading-relaxed text-zinc-600">{formatMonitorRuleText(p.rationale)}</p>
                  <RiskChecks checks={p.risk_checks} />

                  <div className="flex items-center gap-2 pt-1">
                    <button
                      onClick={() => handleConfirm(p)}
                      disabled={!p.risk_passed || submitting}
                      className="inline-flex items-center gap-1 rounded-lg bg-[#1D4ED8] px-4 py-1.5 text-xs font-medium text-white hover:bg-[#1E40AF] disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {p.risk_passed ? <Check className="h-3.5 w-3.5" /> : <ShieldAlert className="h-3.5 w-3.5" />}
                      {p.risk_passed ? '人工确认并记入账本' : '硬风控拦截（禁止执行）'}
                    </button>
                    <button
                      onClick={() => handleReject(p.id)}
                      disabled={submitting}
                      className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-600 hover:bg-zinc-50 disabled:opacity-60"
                    >
                      <X className="h-3.5 w-3.5" />
                      忽略
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Manual Order Form */}
        <div className="rounded-xl border border-zinc-200 bg-white p-5 lg:col-span-5">
          <h2 className="text-sm font-semibold text-zinc-900">模拟下单（实时风控预检）</h2>
          <p className="mt-1 text-xs text-zinc-500">通过风控校验后，订单会直接记入模拟账本。</p>

          <form onSubmit={handleManualOrder} className="mt-4 space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div className="min-w-0">
                <label className="block text-xs font-medium text-zinc-600">股票标的</label>
                <StockSearchSelect
                  className="mt-1"
                  value={mSymbol}
                  selectedName={mName}
                  clearOnSelect={false}
                  placeholder="搜代码或简称..."
                  onSelect={(s) => {
                    setMSymbol(s.symbol)
                    setMName(s.name)
                    setManualRisk([])
                    if (s.price && s.price > 0) setMPrice(String(s.price))
                  }}
                />
              </div>
              <div>
                <label htmlFor="manual-side" className="block text-xs font-medium text-zinc-600">交易方向</label>
                <select
                  id="manual-side"
                  value={mSide}
                  onChange={(e) => {
                    setMSide(e.target.value as 'BUY' | 'SELL')
                    setManualRisk([])
                  }}
                  className={selectClass}
                >
                  <option value="BUY">买入</option>
                  <option value="SELL">卖出</option>
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="manual-price" className="block text-xs font-medium text-zinc-600">委托/参考价 (¥)</label>
                <input
                  id="manual-price"
                  type="number"
                  min="0.01"
                  step="0.01"
                  required
                  value={mPrice}
                  onChange={(e) => {
                    setMPrice(e.target.value)
                    setManualRisk([])
                  }}
                  className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-1.5 text-sm outline-none focus:border-[#1D4ED8]"
                />
              </div>
              <div>
                <label htmlFor="manual-quantity" className="block text-xs font-medium text-zinc-600">数量（股）</label>
                <input
                  id="manual-quantity"
                  type="number"
                  min="1"
                  required
                  value={mQty}
                  onChange={(e) => {
                    setMQty(e.target.value)
                    setManualRisk([])
                  }}
                  className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-1.5 text-sm outline-none focus:border-[#1D4ED8]"
                />
              </div>
            </div>

            <p className="font-num rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-700">
              预估成交额 {hasOrderAmount ? `¥${orderAmount.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}` : '—'} · 占总资产 {orderShare}
            </p>

            <div>
              <label htmlFor="manual-note" className="block text-xs font-medium text-zinc-600">交易逻辑备注</label>
              <input
                id="manual-note"
                value={mNote}
                placeholder="可选：记录本次买卖逻辑（将保留在成交账本中）"
                onChange={(e) => setMNote(e.target.value)}
                className="mt-1 w-full rounded-lg border border-zinc-200 px-3 py-1.5 text-sm outline-none focus:border-[#1D4ED8]"
              />
            </div>

            <RiskChecks checks={manualRisk} />
            <button
              type="submit"
              disabled={loading || submitting}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-[#1D4ED8] px-4 py-2 text-sm font-medium text-white hover:bg-[#1E40AF] disabled:opacity-60"
            >
              提交模拟下单
            </button>
          </form>
        </div>
      </div>

      {/* Current Positions */}
      <div className="rounded-xl border border-zinc-200 bg-white">
        <div className="border-b border-zinc-200 px-5 py-3 text-sm font-semibold text-zinc-900">当前持仓（含 A 股 T+1 可卖股数）</div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-200 bg-slate-50 text-zinc-500">
                <th className="px-4 py-2.5">标的</th>
                <th className="px-3 py-2.5 text-right">总持仓</th>
                <th className="px-3 py-2.5 text-right">T+1可卖</th>
                <th className="px-3 py-2.5 text-right">持仓成本</th>
                <th className="px-3 py-2.5 text-right">最新价</th>
                <th className="px-3 py-2.5 text-right">市值</th>
                <th className="px-4 py-2.5 text-right">浮动盈亏</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-100">
              {!account || account.positions.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-8 text-center text-zinc-400">当前空仓</td>
                </tr>
              ) : (
                account.positions.map((pos) => (
                  <tr key={pos.id}>
                    <td className="px-4 py-2.5 font-medium text-zinc-900">
                      {pos.name} <span className="font-num text-zinc-400">{pos.symbol}</span>
                    </td>
                    <td className="font-num px-3 py-2.5 text-right">{pos.quantity}</td>
                    <td className="font-num px-3 py-2.5 text-right text-zinc-600">{pos.available_quantity}</td>
                    <td className="font-num px-3 py-2.5 text-right">¥{pos.avg_cost.toFixed(2)}</td>
                    <td className="font-num px-3 py-2.5 text-right">¥{pos.last_price.toFixed(2)}</td>
                    <td className="font-num px-3 py-2.5 text-right">¥{pos.market_value.toLocaleString('zh-CN')}</td>
                    <td className={`font-num px-4 py-2.5 text-right font-semibold ${pctClass(pos.unrealized_pnl)}`}>
                      {pos.unrealized_pnl >= 0 ? '+' : ''}¥{pos.unrealized_pnl.toFixed(2)} ({fmtPct(pos.unrealized_pnl_pct)})
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Order History */}
      <div className="rounded-xl border border-zinc-200 bg-white">
        <div className="border-b border-zinc-200 px-5 py-3 text-sm font-semibold text-zinc-900">历史成交账本</div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-200 bg-slate-50 text-zinc-500">
                <th className="px-4 py-2.5">日期</th>
                <th className="px-3 py-2.5">标的</th>
                <th className="px-3 py-2.5">方向</th>
                <th className="px-3 py-2.5 text-right">成交价</th>
                <th className="px-3 py-2.5 text-right">数量</th>
                <th className="px-3 py-2.5 text-right">成交额</th>
                <th className="px-3 py-2.5 text-right">佣金+印花税</th>
                <th className="px-4 py-2.5">备注</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-100">
              {orders.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-8 text-center text-zinc-400">暂无成交记录</td>
                </tr>
              ) : (
                orders.map((o) => (
                  <tr key={o.id}>
                    <td className="font-num px-4 py-2.5 text-zinc-500">{o.trade_date}</td>
                    <td className="px-3 py-2.5 font-medium text-zinc-900">
                      {o.name} <span className="font-num text-zinc-400">{o.symbol}</span>
                    </td>
                    <td className="px-3 py-2.5">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[11px] font-semibold ${
                          o.side === 'BUY' ? 'bg-red-50 text-red-700' : 'bg-emerald-50 text-emerald-700'
                        }`}
                      >
                        {o.side === 'BUY' ? '买入' : '卖出'}
                      </span>
                    </td>
                    <td className="font-num px-3 py-2.5 text-right">¥{Number(o.fill_price).toFixed(2)}</td>
                    <td className="font-num px-3 py-2.5 text-right">{o.quantity}</td>
                    <td className="font-num px-3 py-2.5 text-right">¥{Number(o.amount).toLocaleString('zh-CN')}</td>
                    <td className="font-num px-3 py-2.5 text-right text-zinc-500">
                      ¥{(Number(o.commission) + Number(o.stamp_duty)).toFixed(2)}
                    </td>
                    <td className="px-4 py-2.5 text-zinc-500">{o.note}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

const deskCard = 'min-w-0 rounded-xl border border-zinc-200 bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04)]'

function HoldingsDesk({ onOpenStock, onMonitorChanged }: { onOpenStock: (symbol: string) => void; onMonitorChanged: () => void }) {
  const { showToast } = useToast()
  const [holdings, setHoldings] = useState<RealHolding[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [editor, setEditor] = useState<'manual' | 'import'>()
  const [stopStock, setStopStock] = useState<SelectedStock>()
  const [deletion, setDeletion] = useState<RealHolding>()
  const [deleting, setDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState('')
  const request = useRef<AbortController | null>(null)
  const load = useCallback(async () => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    try {
      const result = await api.listRealHoldings(controller.signal)
      if (!controller.signal.aborted) {
        setHoldings(result)
        setLoadError(false)
      }
    } catch {
      if (!controller.signal.aborted) setLoadError(true)
    }
  }, [])

  useEffect(() => {
    void load()
    const timer = window.setInterval(load, 15000)
    return () => {
      window.clearInterval(timer)
      request.current?.abort()
    }
  }, [load])

  const deleteHolding = async () => {
    if (!deletion) return
    setDeleteError('')
    setDeleting(true)
    try {
      await api.deleteRealHolding(deletion.id)
      setHoldings((rows) => rows?.filter((row) => row.id !== deletion.id) ?? null)
      setDeletion(undefined)
      showToast('持仓记录已删除', 'success')
      await load()
    } catch (error) {
      setDeleteError(error instanceof Error ? error.message : '删除持仓失败')
    } finally {
      setDeleting(false)
    }
  }

  const totals = (holdings ?? []).reduce((sum, row) => ({
    cost: sum.cost + row.quantity * row.avg_cost,
    value: sum.value + (row.market_value ?? 0),
    pnl: sum.pnl + (row.unrealized_pnl ?? 0),
    hits: sum.hits + Number(row.stop_loss_hit),
    quoted: sum.quoted + Number(row.current_price != null),
  }), { cost: 0, value: 0, pnl: 0, hits: 0, quoted: 0 })
  const hasQuoteTotals = holdings?.length === 0 || totals.quoted > 0
  const metrics = [
    { label: '实盘总市值', value: fmtYuan(hasQuoteTotals ? totals.value : null) },
    { label: '持仓总成本', value: fmtYuan(holdings ? totals.cost : null) },
    { label: '浮动总盈亏', value: fmtYuan(hasQuoteTotals ? totals.pnl : null, true), color: pctClass(totals.pnl) },
    { label: '触发止损预警数', value: hasQuoteTotals ? totals.hits.toLocaleString('zh-CN') : '—', color: totals.hits > 0 ? 'text-amber-800' : undefined },
  ]

  return <section className="space-y-4" aria-label="我的实盘持仓">
    <div className="flex items-start gap-2.5 rounded-xl border border-blue-200 bg-blue-50 px-4 py-3 text-sm leading-relaxed text-slate-700">
      <ShieldCheck size={17} strokeWidth={1.5} className="mt-0.5 shrink-0 text-[#1D4ED8]" aria-hidden="true" />
      <p><strong className="text-blue-900">安全只读模式：</strong>仅跟踪您的真实持仓盈亏与止损预警，绝不接触券商密码，也不会对真实账户发起任何下单。</p>
    </div>
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {metrics.map(({ label, value, color }) => (
        <div key={label} className={`p-4 ${deskCard}`}>
          <div className="text-xs font-medium text-zinc-600">{label}</div>
          <div className={`font-num mt-1.5 break-words text-base font-semibold ${color ?? 'text-zinc-900'}`}>{value}</div>
        </div>
      ))}
    </div>
    {loadError ? <p role="status" className="text-sm text-amber-800">持仓行情暂未刷新，系统将自动重试。</p>
      : holdings && totals.quoted < holdings.length && <p className="text-xs text-zinc-600">市值、浮动盈亏和止损预警仅统计有报价的持仓（<span className="font-num">{totals.quoted} / {holdings.length}</span>）。</p>}
    <section className={deskCard}>
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200 px-4 py-3">
        <h2 className="text-sm font-semibold">实盘持仓明细</h2>
        <div className="flex flex-wrap gap-2">
          <button type="button" className={primaryButton} onClick={() => setEditor('import')}><Plus size={16} strokeWidth={1.5} aria-hidden="true" /> 文本/截图智能导入</button>
          <button type="button" className={secondaryButton} onClick={() => setEditor('manual')}><Plus size={16} strokeWidth={1.5} aria-hidden="true" /> 手动录入持仓</button>
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="bg-slate-100 text-zinc-600">
            <tr>{['标的 / 代码', '券商', '股数', '成本价', '现价', '浮动盈亏', '止损 / 止盈位', '操作'].map((label) =>
              <th scope="col" key={label} className="whitespace-nowrap px-3 py-3 font-medium first:pl-4">{label}</th>)}</tr>
          </thead>
          <tbody className="divide-y divide-zinc-200">
            {holdings?.map((row) => <tr key={row.id}>
              <td className="whitespace-nowrap py-3 pl-4 pr-3"><div className="font-medium">{row.name}</div><div className="font-num mt-1 text-zinc-500">{row.symbol}</div></td>
              <td className="px-3 py-3">{row.broker_name}</td>
              <td className="font-num whitespace-nowrap px-3 py-3">{row.quantity.toLocaleString('zh-CN')}</td>
              <td className="font-num whitespace-nowrap px-3 py-3">{fmtYuan(row.avg_cost)}</td>
              <td className="font-num whitespace-nowrap px-3 py-3">
                {fmtYuan(row.current_price)}
                {row.current_change_pct != null && <div className={`mt-1 ${pctClass(row.current_change_pct)}`}>{fmtPct(row.current_change_pct)}</div>}
              </td>
              <td className={`font-num whitespace-nowrap px-3 py-3 ${pctClass(row.unrealized_pnl)}`}>
                <div className="font-semibold">{fmtYuan(row.unrealized_pnl, true)}</div>
                {row.unrealized_pnl_pct != null && <div className="mt-1">{fmtPct(row.unrealized_pnl_pct)}</div>}
              </td>
              <td className="whitespace-nowrap px-3 py-3">
                <div className="font-num">{fmtYuan(row.stop_loss_price)} / {fmtYuan(row.take_profit_price)}</div>
                {row.stop_loss_hit && <span className="mt-1 inline-flex rounded-md bg-amber-50 px-1.5 py-0.5 font-medium text-amber-800">触及止损</span>}
              </td>
              <td className="px-3 py-3"><div className="flex items-center gap-1 whitespace-nowrap">
                <button type="button" onClick={() => onOpenStock(row.symbol)} className="inline-flex min-h-8 cursor-pointer items-center gap-1 rounded px-1 text-[#1D4ED8] hover:bg-blue-50">
                  投研 <ArrowUpRight size={13} strokeWidth={1.5} aria-hidden="true" />
                </button>
                <button type="button" onClick={() => setStopStock({ symbol: row.symbol, name: row.name, price: row.stop_loss_price ?? undefined })}
                  className="inline-flex min-h-8 cursor-pointer items-center gap-1 rounded px-1 text-[#1D4ED8] hover:bg-blue-50">
                  <BellPlus size={14} strokeWidth={1.5} aria-hidden="true" /> 设止损条件单
                </button>
                <button type="button" aria-label={`删除持仓 ${row.name}`} title="删除" onClick={() => {
                  setDeleteError('')
                  setDeletion(row)
                }}
                  className="inline-flex size-8 cursor-pointer items-center justify-center rounded text-zinc-600 hover:bg-red-50 hover:text-red-700">
                  <Trash2 size={15} strokeWidth={1.5} aria-hidden="true" />
                </button>
              </div></td>
            </tr>)}
            {!holdings?.length && <tr><td colSpan={8} className="px-4 py-8 text-center text-sm text-zinc-500">
              {loadError ? '暂时无法读取持仓' : holdings ? '暂无实盘持仓，可导入券商持仓或手动录入' : '正在读取实盘持仓…'}
            </td></tr>}
          </tbody>
        </table>
      </div>
    </section>
    {editor && <HoldingEntryDialog kind={editor} onClose={() => setEditor(undefined)} onSaved={() => {
      setEditor(undefined)
      void load()
    }} />}
    {stopStock && <MonitorRuleDialog initialStock={stopStock} stopLoss onClose={() => setStopStock(undefined)} onCreated={() => {
      setStopStock(undefined)
      onMonitorChanged()
    }} />}
    {deletion && <WorkbenchDialog title="删除持仓记录" busy={deleting} error={deleteError} onClose={() => setDeletion(undefined)}>
      <p className="text-sm text-zinc-700">删除「{deletion.broker_name}」下「{deletion.name}」的本地持仓记录？</p>
      <div className="mt-4 flex justify-end gap-2">
        <button type="button" className={secondaryButton} disabled={deleting} onClick={() => setDeletion(undefined)}>取消</button>
        <button type="button" className={primaryButton} disabled={deleting} onClick={() => void deleteHolding()}>{deleting ? '删除中…' : '确认删除'}</button>
      </div>
    </WorkbenchDialog>}
  </section>
}

function readHoldingImage(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(new Error('无法读取所选截图'))
    reader.readAsDataURL(file)
  })
}

function HoldingEntryDialog({ kind, onClose, onSaved }: { kind: 'manual' | 'import'; onClose: () => void; onSaved: () => void }) {
  const { showToast } = useToast()
  const [importMode, setImportMode] = useState<'text' | 'image'>('text')
  const [file, setFile] = useState<File>()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const importing = kind === 'import'

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const broker_name = String(data.get('broker') ?? '').trim()
    if (!broker_name) {
      setProblem('请输入券商名称')
      return
    }
    setProblem('')
    setBusy(true)
    try {
      if (!importing) {
        const stopLoss = data.get('stopLoss')
        const takeProfit = data.get('takeProfit')
        await api.createRealHolding({
          symbol: String(data.get('symbol')).trim(), broker_name,
          quantity: Number(data.get('quantity')), avg_cost: Number(data.get('cost')),
          stop_loss_price: stopLoss ? Number(stopLoss) : null,
          take_profit_price: takeProfit ? Number(takeProfit) : null,
        })
        showToast('持仓已录入', 'success')
      } else {
        const payload = { broker_name, auto_save: true }
        let result
        if (importMode === 'text') {
          const text = String(data.get('text') ?? '').trim()
          if (!text) throw new Error('请粘贴券商持仓文本或 CSV')
          result = await api.importHoldingsText({ ...payload, text })
        } else {
          if (!file) throw new Error('请选择一张持仓截图')
          if (!/^image\/(?:png|jpeg|webp|gif)$/i.test(file.type)) throw new Error('请选择 PNG、JPEG、WebP 或 GIF 截图')
          if (file.size > 7_499_970) throw new Error('请选择小于 7.5 MB 的截图')
          const image_base64 = await readHoldingImage(file)
          result = await api.importHoldingsImage({ ...payload, image_base64 })
        }
        if (result.saved_count === 0) {
          setProblem('未识别到有效持仓，请检查代码、股数和成本价')
          return
        }
        showToast(`已导入 ${result.saved_count} 条持仓`, 'success')
      }
      onSaved()
    } catch (error) {
      setProblem(error instanceof Error ? error.message : '保存持仓失败')
    } finally {
      setBusy(false)
    }
  }

  return <WorkbenchDialog title={importing ? '文本/截图智能导入' : '手动录入持仓'} busy={busy} error={problem} onClose={onClose}>
    {importing && <div role="group" aria-label="导入方式" className="mb-3 flex gap-1 border-b border-zinc-200">
      <button type="button" disabled={busy} aria-pressed={importMode === 'text'} onClick={() => setImportMode('text')} className={tabClass(importMode === 'text')}>粘贴文本 / CSV</button>
      <button type="button" disabled={busy} aria-pressed={importMode === 'image'} onClick={() => setImportMode('image')} className={tabClass(importMode === 'image')}>上传持仓截图</button>
    </div>}
    <form onSubmit={save} className="space-y-4">
      <fieldset disabled={busy} className="grid min-w-0 gap-4 sm:grid-cols-2">
        <label className="text-sm font-medium">券商
          <input name="broker" required maxLength={64} defaultValue="主券商" className={fieldClass} />
        </label>
        {!importing && <>
          <label className="text-sm font-medium">A 股代码
            <input name="symbol" required inputMode="numeric" pattern="[0-9]{6}" maxLength={6} placeholder="600519" className={`font-num ${fieldClass}`} />
          </label>
          <label className="text-sm font-medium">持仓股数
            <input name="quantity" required type="number" min="1" max="2147483647" step="1" className={`font-num ${fieldClass}`} />
          </label>
          <label className="text-sm font-medium">每股成本价（元）
            <input name="cost" required type="number" min="0.000001" step="any" className={`font-num ${fieldClass}`} />
          </label>
          <label className="text-sm font-medium">止损价（可选）
            <input name="stopLoss" type="number" min="0.000001" step="any" className={`font-num ${fieldClass}`} />
          </label>
          <label className="text-sm font-medium">止盈价（可选）
            <input name="takeProfit" type="number" min="0.000001" step="any" className={`font-num ${fieldClass}`} />
          </label>
        </>}
        {importing && <>
          <p className="text-xs leading-relaxed text-zinc-600 sm:col-span-2">同一券商下的同一股票会更新股数与成本价。请核对导入后的持仓明细。</p>
          {importMode === 'text' ? <label className="text-sm font-medium sm:col-span-2">券商持仓文本 / CSV
            <textarea name="text" required rows={6} maxLength={100000} placeholder={'证券代码,证券名称,持仓数量,成本价\n600519,贵州茅台,100,1500.00'}
              className={`font-num ${fieldClass}`} />
          </label> : <label className="text-sm font-medium sm:col-span-2">券商持仓截图
            <input type="file" accept=".png,.jpg,.jpeg,.webp,.gif"
              onChange={(event) => setFile(event.target.files?.[0])} className={`${fieldClass} file:mr-2 file:cursor-pointer file:rounded-md file:border-0 file:bg-blue-50 file:px-2 file:py-1 file:text-[#1D4ED8]`} />
            <span className="mt-1 block text-xs font-normal text-zinc-600">{file ? file.name : '支持 PNG、JPEG、WebP 或 GIF。图片识别需要已配置的视觉模型。'}</span>
          </label>}
        </>}
      </fieldset>
      <div className="flex justify-end gap-2">
        <button type="button" className={secondaryButton} disabled={busy} onClick={onClose}>取消</button>
        <button type="submit" className={primaryButton} disabled={busy}>
          {importing && <Upload size={15} strokeWidth={1.5} aria-hidden="true" />}
          {busy ? '处理中…' : importing ? '识别并导入' : '保存持仓'}
        </button>
      </div>
    </form>
  </WorkbenchDialog>
}

const journalLabels: Record<JournalCategory, string> = {
  DISCIPLINE: '纪律规则', MISTAKE: '错误复盘', WIN_PATTERN: '有效模式', PREFERENCE: '交易偏好',
}

function JournalDesk() {
  const { showToast } = useToast()
  const [memories, setMemories] = useState<JournalMemory[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [busy, setBusy] = useState<'saving' | 'reviewing' | 'deleting'>()
  const [deletion, setDeletion] = useState<JournalMemory>()
  const [deleteError, setDeleteError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    api.listJournal(controller.signal).then((items) => {
      if (!controller.signal.aborted) setMemories(items)
    }).catch((error) => {
      if (!controller.signal.aborted) {
        setLoadError(true)
        showToast(error instanceof Error ? error.message : '读取交易记忆失败', 'error')
      }
    })
    return () => controller.abort()
  }, [showToast])

  const mutate = async (operation: typeof busy, change: () => Promise<void>) => {
    setDeleteError('')
    setBusy(operation)
    try {
      await change()
    } catch (error) {
      const message = error instanceof Error ? error.message : '交易记忆操作失败'
      if (operation === 'deleting') setDeleteError(message)
      else showToast(message, 'error')
    } finally {
      setBusy(undefined)
    }
  }

  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    const title = String(data.get('title')).trim()
    const content = String(data.get('content')).trim()
    if (!title || !content) {
      showToast('请填写标题和内容', 'error')
      return
    }
    void mutate('saving', async () => {
      const memory = await api.createJournalMemory({ category: data.get('category') as JournalCategory, title, content })
      setMemories((rows) => [memory, ...(rows ?? [])])
      form.reset()
      showToast('交易记忆已保存', 'success')
    })
  }

  const review = () => mutate('reviewing', async () => {
    const result = await api.reviewJournal()
    if (!result.memory) throw new Error('纪律复盘已生成，记忆保存失败')
    const memory = result.memory
    setMemories((rows) => [memory, ...(rows ?? [])])
    showToast(result.model_used === 'rule-engine' ? '规则复盘已保存至交易记忆' : 'AI 纪律复盘已保存至交易记忆', 'success')
  })

  return <section className="space-y-4" aria-label="交易纪律复盘与 AI 记忆">
    <div className={`p-4 ${deskCard}`}>
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200 pb-3">
        <div>
          <h2 className="text-sm font-semibold">交易纪律复盘与 AI 记忆</h2>
          <p className="mt-1 text-xs text-zinc-600">最新 <span className="font-num">5</span> 条记忆会自动提供给 AI 投研团队的基金经理与风控官。</p>
        </div>
        <button type="button" className={primaryButton} disabled={Boolean(busy) || (!memories && !loadError)} onClick={() => void review()}>
          <Sparkles size={16} strokeWidth={1.5} aria-hidden="true" /> {busy === 'reviewing' ? '正在生成纪律复盘…' : '一键生成 AI 纪律复盘'}
        </button>
      </div>
      <form onSubmit={save} className="mt-4 space-y-3">
        <fieldset disabled={Boolean(busy) || (!memories && !loadError)} className="grid gap-3 sm:grid-cols-[12rem_1fr]">
          <label className="text-sm font-medium">记忆分类
            <select name="category" className={selectClass}>{Object.entries(journalLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
          </label>
          <label className="text-sm font-medium">标题
            <input name="title" required maxLength={128} className={fieldClass} placeholder="例如：记录开仓依据" />
          </label>
          <label className="text-sm font-medium sm:col-span-2">纪律或复盘记录
            <textarea name="content" required rows={3} className={fieldClass} />
          </label>
        </fieldset>
        <div className="flex justify-end"><button className={secondaryButton} disabled={Boolean(busy) || (!memories && !loadError)}>
          <Plus size={15} strokeWidth={1.5} aria-hidden="true" /> {busy === 'saving' ? '保存中…' : '添加交易记忆'}
        </button></div>
      </form>
    </div>
    {memories?.map((memory) => <article key={memory.id} className={`space-y-3 p-4 ${deskCard}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="break-words text-sm font-semibold">{memory.title}</h3>
            <span className="rounded-md bg-blue-50 px-2 py-0.5 text-xs font-medium text-[#1D4ED8]">{journalLabels[memory.category]}</span>
            {memory.source === 'AI_REVIEW' && <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs text-zinc-700">
              自动复盘
            </span>}
          </div>
          <div className="font-num mt-1 flex flex-wrap gap-x-2 text-xs text-zinc-500">
            <time dateTime={memory.created_at}>{fmtChinaTime(memory.created_at)}</time>{memory.symbol && <span>{memory.symbol}</span>}
          </div>
        </div>
        <button type="button" title="删除" aria-label={`删除记忆 ${memory.title}`} disabled={Boolean(busy)} onClick={() => {
          setDeleteError('')
          setDeletion(memory)
        }}
          className="inline-flex size-8 cursor-pointer items-center justify-center rounded-md text-zinc-600 hover:bg-red-50 hover:text-red-700 disabled:opacity-50">
          <Trash2 size={15} strokeWidth={1.5} aria-hidden="true" />
        </button>
      </div>
      <div className="max-w-[68ch]"><MarkdownView text={memory.content} /></div>
    </article>)}
    {!memories?.length && <p className={`px-4 py-8 text-center text-sm text-zinc-500 ${deskCard}`}>
      {loadError ? '暂时无法读取交易记忆' : memories ? '暂无交易记忆' : '正在读取交易记忆…'}
    </p>}
    {deletion && <WorkbenchDialog title="删除交易记忆" busy={busy === 'deleting'} error={deleteError} onClose={() => setDeletion(undefined)}>
      <p className="text-sm text-zinc-700">删除「{deletion.title}」？</p>
      <div className="mt-4 flex justify-end gap-2">
        <button type="button" className={secondaryButton} disabled={busy === 'deleting'} onClick={() => setDeletion(undefined)}>取消</button>
        <button type="button" className={primaryButton} disabled={busy === 'deleting'} onClick={() => void mutate('deleting', async () => {
          await api.deleteJournalMemory(deletion.id)
          setMemories((rows) => rows?.filter((row) => row.id !== deletion.id) ?? [])
          setDeletion(undefined)
          showToast('交易记忆已删除', 'success')
        })}>{busy === 'deleting' ? '删除中…' : '确认删除'}</button>
      </div>
    </WorkbenchDialog>}
  </section>
}
