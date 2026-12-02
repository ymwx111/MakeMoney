import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { Check, X, Info, Plus, RotateCcw, ShieldAlert, ShieldCheck, Sparkles, Trash2 } from 'lucide-react'
import { api, fmtChinaTime, fmtPct, fmtYuan, formatProposalSource, pctClass, type AccountSummary, type GuardianAccount, type GuardianManualTrade, type JournalCategory, type JournalMemory, type OrderIntent, type RiskCheckItem, type TradeProposal } from '../api/client'
import { MarkdownView } from '../components/MarkdownView'
import { RiskChecks } from '../components/RiskChecks'
import { StockSearchSelect } from '../components/StockSearchSelect'
import { useToast } from '../components/Toast'
import { WorkbenchDialog } from '../components/WorkbenchDialog'
import { fieldClass, panelClass, primaryButton, secondaryButton, selectClass, tabClass } from '../components/workbenchStyles'
import { executionIntentLabels, formatMonitorRuleText } from '../monitorFormat'
import type { RouteNavigate, TradeDeskTab } from '../navigation'

const tradeTabs = {
  ledger: '守护账户账本',
  journal: '纪律复盘与交易记忆',
  paper: '独立模拟账',
} as const

export function TradeDeskPage({ onChanged, accountId, onNavigate, initialTab = 'ledger' }: {
  onChanged: () => void | Promise<void>
  accountId?: number
  onNavigate?: RouteNavigate
  initialTab?: TradeDeskTab
}) {
  const [tab, setTab] = useState<TradeDeskTab>(initialTab)
  const [accounts, setAccounts] = useState<GuardianAccount[]>()
  const [scopeId, setScopeId] = useState(accountId)
  const [accountError, setAccountError] = useState(false)
  const account = accounts?.find((item) => item.id === scopeId)

  useEffect(() => {
    const controller = new AbortController()
    api.getGuardianAccounts(controller.signal).then((rows) => {
      if (controller.signal.aborted) return
      const supported = rows.filter((row) => row.mode !== 'PAPER')
      setAccounts(supported)
      setScopeId((current) => supported.some((row) => row.id === current) ? current : supported[0]?.id)
    }).catch(() => {
      if (!controller.signal.aborted) setAccountError(true)
    })
    return () => controller.abort()
  }, [])

  return <div className="space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-xl font-semibold tracking-tight">账本与纪律复盘</h1>
      {tab !== 'paper' && accounts && accounts.length > 0 && <label className="flex items-center gap-2 text-sm font-medium text-zinc-700">
        守护账户
        <select aria-label="账本守护账户" className="max-w-52 rounded-lg border border-zinc-200 bg-white px-2 py-2 text-sm" value={scopeId ?? ''} onChange={(event) => setScopeId(event.target.value ? Number(event.target.value) : undefined)}>
          {tab === 'journal' && <option value="">历史交易记忆</option>}
          {accounts.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>}
    </header>
    <div role="group" aria-label="账本与复盘分类" className="flex flex-wrap gap-1 border-b border-zinc-200">
      {(Object.keys(tradeTabs) as (keyof typeof tradeTabs)[]).map((key) => (
        <button key={key} type="button" aria-pressed={tab === key} className={tabClass(tab === key)} onClick={() => {
          if (key === 'ledger' && !scopeId) setScopeId(accounts?.[0]?.id)
          setTab(key)
        }}>{tradeTabs[key]}</button>
      ))}
    </div>
    {tab === 'paper' && <PaperDesk onChanged={onChanged} />}
    {tab === 'ledger' && (account ? <GuardianLedger key={account.id} account={account} onNavigate={onNavigate} />
      : <p className={`px-4 py-8 text-sm text-zinc-600 ${panelClass}`}>{accountError ? '暂时无法读取守护账户' : !accounts ? '正在读取守护账户…' : '暂无守护账户'}</p>)}
    {tab === 'journal' && (account || accounts ? <JournalDesk key={account?.id ?? 'legacy'} accountId={account?.id} canReview={!!account || accounts?.length === 0} />
      : <p className={`px-4 py-8 text-sm text-zinc-600 ${panelClass}`}>{accountError ? '暂时无法确认复盘账户' : '正在读取守护账户…'}</p>)}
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
        <p><strong className="text-blue-900">本地模拟账</strong> · 初始资金 <span className="font-num">¥500,000</span>，执行 A 股 <span className="font-num">T+1</span> 与风控规则。</p>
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
              <h2 className="text-sm font-semibold text-zinc-900">待人工确认交易提案 <span className="font-num">({pending.length})</span></h2>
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
        <div className="border-b border-zinc-200 px-5 py-3 text-sm font-semibold text-zinc-900">当前持仓（含 A 股 <span className="font-num">T+1</span> 可卖股数）</div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-200 bg-slate-50 text-zinc-500">
                <th className="px-4 py-2.5">标的</th>
                <th className="px-3 py-2.5 text-right">总持仓</th>
                <th className="px-3 py-2.5 text-right"><span className="font-num">T+1</span> 可卖</th>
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

const deskCard = panelClass

function GuardianLedger({ account, onNavigate }: { account: GuardianAccount; onNavigate?: RouteNavigate }) {
  const [trades, setTrades] = useState<GuardianManualTrade[]>()
  const [intents, setIntents] = useState<OrderIntent[]>()
  const [failed, setFailed] = useState<string[]>([])

  useEffect(() => {
    const controller = new AbortController()
    void Promise.allSettled([
      api.listGuardianManualTrades(account.id, controller.signal), api.listOrderIntents(account.id, controller.signal),
    ]).then(([tradeResult, intentResult]) => {
      if (controller.signal.aborted) return
      const errors: string[] = []
      if (tradeResult.status === 'fulfilled') setTrades(tradeResult.value)
      else errors.push('交割单')
      if (intentResult.status === 'fulfilled') setIntents(intentResult.value)
      else errors.push('券商委托')
      setFailed(errors)
    })
    return () => controller.abort()
  }, [account.id])

  return <div className="space-y-4">
    {failed.length > 0 && <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">{failed.join('、')}暂时无法读取。</p>}
    <section className={deskCard}>
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200 px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold">交割单成交</h2>
          <p className="mt-1 text-xs text-zinc-600">来自已确认的交割单导入，保留成交编号与导入批次。</p>
        </div>
        {onNavigate && <button type="button" className={secondaryButton} onClick={() => onNavigate({ tab: 'guardian-home', accountId: account.id })}>前往守护台导入</button>}
      </header>
      {trades?.length ? <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="bg-slate-100 text-zinc-600"><tr>
            {['成交日期', '证券', '方向', '数量', '成交价', '编号 / 批次'].map((label) => <th key={label} scope="col" className="whitespace-nowrap px-3 py-2.5 font-medium">{label}</th>)}
          </tr></thead>
          <tbody className="divide-y divide-zinc-200">{trades.map((trade) => <tr key={trade.id}>
            <td className="font-num whitespace-nowrap px-3 py-2.5">{trade.trade_date}{trade.trade_time && ` ${trade.trade_time}`}</td>
            <td className="px-3 py-2.5"><div className="whitespace-nowrap font-medium">{trade.name || trade.symbol}</div><span className="font-num text-zinc-600">{trade.symbol}</span></td>
            <td className={`whitespace-nowrap px-3 py-2.5 ${trade.side === 'BUY' ? 'ashare-up' : 'ashare-down'}`}>{trade.side === 'BUY' ? '买入' : '卖出'}</td>
            <td className="font-num px-3 py-2.5">{trade.quantity.toLocaleString('zh-CN')}</td>
            <td className="font-num whitespace-nowrap px-3 py-2.5">{fmtYuan(Number(trade.price))}</td>
            <td className="font-num max-w-44 break-words px-3 py-2.5">#{trade.id} · {trade.broker_trade_id}<div className="text-zinc-600">批次 #{trade.batch_id}</div></td>
          </tr>)}</tbody>
        </table>
      </div> : <p className="px-4 py-7 text-sm text-zinc-600">{failed.includes('交割单') ? '交割单暂不可用' : trades ? '当前账户暂无已入账成交' : '正在读取入账成交…'}</p>}
    </section>
    <section className={deskCard}>
      <header className="border-b border-zinc-200 px-4 py-3">
        <h2 className="text-sm font-semibold">{account.mode === 'QMT_SIM' ? 'miniQMT 仿真委托' : 'miniQMT 委托与成交状态'}</h2>
        <p className="mt-1 text-xs text-zinc-600">实际成交价与数量以券商交割单为准。</p>
      </header>
      {intents?.length ? <ul className="divide-y divide-zinc-200">{intents.map((intent) => <li key={intent.id} className="flex flex-wrap items-start justify-between gap-2 px-4 py-3 text-xs">
        <div>
          <p><strong className="text-sm">{intent.name || intent.symbol}</strong> <span className="font-num text-zinc-600">{intent.symbol} · #{intent.id}</span></p>
          <p className="font-num mt-1 text-zinc-600">{intent.side === 'BUY' ? '买入' : '卖出'}委托 · {intent.quantity.toLocaleString('zh-CN')} 股 · {fmtYuan(Number(intent.price))}
            {intent.condition_id != null && ` · 条件单 #${intent.condition_id}`}</p>
        </div>
        <div className="text-right">
          <p className={intent.status === 'UNKNOWN' ? 'font-semibold text-amber-800' : 'font-medium text-zinc-700'}>{executionIntentLabels[intent.status]}</p>
          <p className="font-num mt-1 text-zinc-600">{fmtChinaTime(intent.updated_at)}{intent.broker_order_id && ` · 券商编号 ${intent.broker_order_id}`}</p>
        </div>
      </li>)}</ul> : <p className="px-4 py-7 text-sm text-zinc-600">{failed.includes('券商委托') ? '券商委托暂不可用' : intents ? '当前账户暂无券商委托' : '正在读取券商委托…'}</p>}
    </section>
    <section className={`flex flex-wrap items-center justify-between gap-2 px-4 py-3 ${deskCard}`}>
      <div>
        <h2 className="text-sm font-semibold">手工持仓账</h2>
        <p className="mt-1 text-xs text-zinc-600">持仓变更记录账户快照，交割单记录实际成交。</p>
      </div>
      {onNavigate && <button type="button" className={secondaryButton} onClick={() => onNavigate({ tab: 'guardian-home', accountId: account.id })}>查看持仓守护台</button>}
    </section>
  </div>
}

const journalLabels: Record<JournalCategory, string> = {
  DISCIPLINE: '纪律规则', MISTAKE: '错误复盘', WIN_PATTERN: '有效模式', PREFERENCE: '交易偏好',
}

function JournalDesk({ accountId, canReview }: { accountId?: number; canReview: boolean }) {
  const { showToast } = useToast()
  const [memories, setMemories] = useState<JournalMemory[] | null>(null)
  const [loadError, setLoadError] = useState(false)
  const [busy, setBusy] = useState<'saving' | 'reviewing' | 'deleting'>()
  const [deletion, setDeletion] = useState<JournalMemory>()
  const [deleteError, setDeleteError] = useState('')
  const [reviewDraft, setReviewDraft] = useState<{ review: string; model_used: string }>()

  useEffect(() => {
    const controller = new AbortController()
    api.listJournal(controller.signal, { account_id: accountId }).then((items) => {
      if (!controller.signal.aborted) setMemories(items)
    }).catch((error) => {
      if (!controller.signal.aborted) {
        setLoadError(true)
        showToast(error instanceof Error ? error.message : '读取交易记忆失败', 'error')
      }
    })
    return () => controller.abort()
  }, [accountId, showToast])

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
      const memory = await api.createJournalMemory({ category: data.get('category') as JournalCategory, title, content, account_id: accountId })
      setMemories((rows) => [memory, ...(rows ?? [])])
      form.reset()
      showToast('交易记忆已保存', 'success')
    })
  }

  const review = () => mutate('reviewing', async () => {
    const intents = accountId === undefined ? [] : await api.listOrderIntents(accountId).catch(() => [])
    const references = intents.filter((item) => item.broker_order_id || item.condition_id != null).slice(0, 12)
    const evidence = references.map((item) => [
      `委托 #${item.id}`, item.symbol, executionIntentLabels[item.status],
      item.condition_id == null ? '' : `条件单 #${item.condition_id}`,
    ].filter(Boolean).join(' · '))
    const result = await api.reviewJournal({ account_id: accountId, auto_save: false, text: evidence.join('\n') })
    setReviewDraft(result)
  })

  const saveReview = () => {
    if (!reviewDraft) return
    void mutate('saving', async () => {
      const memory = await api.createJournalMemory({
        category: 'DISCIPLINE', title: '交易纪律复盘', content: reviewDraft.review, account_id: accountId, source: 'AI_REVIEW',
      })
      setReviewDraft(undefined)
      setMemories((rows) => [memory, ...(rows ?? [])])
      showToast('纪律复盘已保存至交易记忆', 'success')
    })
  }

  return <section className="space-y-4" aria-label="交易纪律复盘与 AI 记忆">
    <div className={`p-4 ${deskCard}`}>
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200 pb-3">
        <div>
          <h2 className="text-sm font-semibold">交易纪律复盘与 AI 记忆</h2>
          <p className="mt-1 text-xs text-zinc-600">{accountId ? '根据当前守护账户的成交与交易记忆复盘。'
            : canReview ? '根据历史模拟成交与交易记忆复盘。' : '历史交易记忆 · 选择守护账户后可生成成交复盘。'}</p>
        </div>
        {canReview && <button type="button" className={primaryButton} disabled={Boolean(busy) || (!memories && !loadError)} onClick={() => void review()}>
          <Sparkles size={16} strokeWidth={1.5} aria-hidden="true" /> {busy === 'reviewing' ? '正在生成纪律复盘…' : '生成纪律复盘草稿'}
        </button>}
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
    {reviewDraft && <article className={`space-y-3 p-4 ${deskCard}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">{reviewDraft.model_used === 'rule-engine' ? '规则复盘草稿' : 'AI 纪律复盘草稿'}</h3>
        <span className="text-xs text-zinc-600">待确认</span>
      </div>
      <div className="max-w-[68ch] break-words"><MarkdownView text={reviewDraft.review} /></div>
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className={secondaryButton} disabled={!!busy} onClick={() => setReviewDraft(undefined)}>丢弃草稿</button>
        <button type="button" className={primaryButton} disabled={!!busy} onClick={saveReview}>{busy === 'saving' ? '保存中…' : '确认保存至交易记忆'}</button>
      </div>
    </article>}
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
          await api.deleteJournalMemory(deletion.id, accountId)
          setMemories((rows) => rows?.filter((row) => row.id !== deletion.id) ?? [])
          setDeletion(undefined)
          showToast('交易记忆已删除', 'success')
        })}>{busy === 'deleting' ? '删除中…' : '确认删除'}</button>
      </div>
    </WorkbenchDialog>}
  </section>
}
