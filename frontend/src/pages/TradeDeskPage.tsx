import { useEffect, useState } from 'react'
import { Check, X, Plus, RotateCcw, ShieldCheck } from 'lucide-react'
import { api, fmtPct, pctClass, type AccountSummary, type TradeProposal } from '../api/client'
import { RiskChecks } from '../components/RiskChecks'
import { StockSearchSelect } from '../components/StockSearchSelect'

export function TradeDeskPage({ onChanged }: { onChanged: () => void }) {
  const [account, setAccount] = useState<AccountSummary | null>(null)
  const [proposals, setProposals] = useState<TradeProposal[]>([])
  const [orders, setOrders] = useState<any[]>([])
  const [loading, setLoading] = useState(true)

  // Quick manual proposal form
  const [mSymbol, setMSymbol] = useState('600206')
  const [mName, setMName] = useState('有研新材')
  const [mSide, setMSide] = useState<'BUY' | 'SELL'>('BUY')
  const [mPrice, setMPrice] = useState('45.24')
  const [mQty, setMQty] = useState('100')
  const [mNote, setMNote] = useState('手动验证交易提案与硬风控')

  const loadData = async () => {
    setLoading(true)
    try {
      const res = await api.getTradesOverview()
      setAccount(res.account)
      setProposals(res.proposals || [])
      setOrders(res.orders || [])
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadData()
  }, [])

  const handleCreateManual = async () => {
    try {
      await api.createProposal({
        symbol: mSymbol,
        side: mSide,
        price: Number(mPrice),
        quantity: Number(mQty),
        rationale: mNote,
        source: 'MANUAL',
      })
      await loadData()
      onChanged()
    } catch (e: any) {
      alert(e.message)
    }
  }

  const handleConfirm = async (p: TradeProposal) => {
    try {
      await api.confirmProposal(p.id, {
        price: p.suggested_price,
        quantity: p.suggested_quantity,
        note: 'Web交易台人工确认执行',
      })
      await loadData()
      onChanged()
    } catch (e: any) {
      alert(e.message)
    }
  }

  const handleReject = async (id: number) => {
    try {
      await api.rejectProposal(id, '人工评估暂不执行')
      await loadData()
      onChanged()
    } catch (e: any) {
      alert(e.message)
    }
  }

  const handleReset = async () => {
    if (!confirm('确认重置模拟盘账本为 500,000 元初始资金？（清空当前持仓与成交记录）')) return
    await api.resetAccount(500000)
    await loadData()
    onChanged()
  }

  const pending = proposals.filter((p) => p.status === 'PENDING')

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-zinc-900">交易信号与账本（人工确认执行）</h1>
          <p className="mt-0.5 text-sm text-zinc-500">
            所有 AI/策略交易提案均须通过硬风控校验并由你人工点击确认；已遵循 A 股 T+1 结算并预留 QMT/PTrade 实盘网关接口
          </p>
        </div>
        <button
          onClick={handleReset}
          className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs font-medium text-zinc-600 hover:bg-zinc-50"
        >
          <RotateCcw className="h-3.5 w-3.5" />
          重置模拟账本
        </button>
      </div>

      {/* Account Summary Row */}
      {account && (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
          {[
            { label: '账户总资产', val: `¥${account.total_equity.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}`, cls: 'text-zinc-900' },
            { label: '可用现金', val: `¥${account.cash.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}`, cls: 'text-zinc-900' },
            { label: '持仓市值', val: `¥${account.market_value.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}`, cls: 'text-zinc-900' },
            { label: '累计盈亏', val: `${account.total_pnl >= 0 ? '+' : ''}¥${account.total_pnl.toFixed(2)} (${fmtPct(account.total_pnl_pct)})`, cls: pctClass(account.total_pnl) },
            { label: '当前仓位 / 模式', val: `${account.position_ratio_pct}% · 人工确认`, cls: 'text-[#1D4ED8]' },
          ].map((c) => (
            <div key={c.label} className="rounded-xl border border-zinc-200 bg-white p-4">
              <div className="text-xs text-zinc-400">{c.label}</div>
              <div className={`font-num mt-1.5 text-base font-semibold ${c.cls}`}>{c.val}</div>
            </div>
          ))}
        </div>
      )}

      {/* Main 7:5 Split: Pending Proposals + Manual Proposal Creator */}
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
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-zinc-500">{p.source}</span>
                    </div>
                    <div className="font-num text-sm font-semibold text-zinc-900">
                      ¥{p.suggested_price.toFixed(2)} × {p.suggested_quantity} 股
                    </div>
                  </div>

                  <p className="text-xs leading-relaxed text-zinc-600">{p.rationale}</p>
                  <RiskChecks checks={p.risk_checks} />

                  <div className="flex items-center gap-2 pt-1">
                    <button
                      onClick={() => handleConfirm(p)}
                      disabled={!p.risk_passed}
                      className="inline-flex items-center gap-1 rounded-lg bg-[#1D4ED8] px-4 py-1.5 text-xs font-medium text-white hover:bg-[#1E40AF] disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <Check className="h-3.5 w-3.5" />
                      {p.risk_passed ? '人工确认并记入账本' : '硬风控拦截（禁止执行）'}
                    </button>
                    <button
                      onClick={() => handleReject(p.id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-600 hover:bg-zinc-50"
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

        {/* Manual Proposal Form */}
        <div className="rounded-xl border border-zinc-200 bg-white p-5 lg:col-span-5">
          <h2 className="text-sm font-semibold text-zinc-900">手动录入交易提案（同步实盘 / 测试风控）</h2>
          <p className="mt-1 text-xs text-zinc-500">提交后会经过相同的确定性硬风控校验并进入左侧待确认队列</p>

          <div className="mt-4 space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div>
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
                    if (s.price && s.price > 0) setMPrice(String(s.price))
                  }}
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-zinc-600">交易方向</label>
                <select
                  value={mSide}
                  onChange={(e) => setMSide(e.target.value as 'BUY' | 'SELL')}
                  className="mt-1 w-full rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-sm outline-none focus:border-[#1D4ED8]"
                >
                  <option value="BUY">买入 (BUY)</option>
                  <option value="SELL">卖出 (SELL)</option>
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-zinc-600">委托/参考价 (¥)</label>
                <input
                  type="number"
                  step="0.01"
                  value={mPrice}
                  onChange={(e) => setMPrice(e.target.value)}
                  className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-1.5 text-sm outline-none focus:border-[#1D4ED8]"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-zinc-600">数量 (100股整数倍)</label>
                <input
                  type="number"
                  step="100"
                  value={mQty}
                  onChange={(e) => setMQty(e.target.value)}
                  className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-1.5 text-sm outline-none focus:border-[#1D4ED8]"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-zinc-600">交易逻辑备注</label>
              <input
                value={mNote}
                onChange={(e) => setMNote(e.target.value)}
                className="mt-1 w-full rounded-lg border border-zinc-200 px-3 py-1.5 text-sm outline-none focus:border-[#1D4ED8]"
              />
            </div>

            <button
              onClick={handleCreateManual}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-[#1D4ED8] px-4 py-2 text-sm font-medium text-white hover:bg-[#1E40AF]"
            >
              <Plus className="h-4 w-4" />
              生成提案并执行风控预检
            </button>
          </div>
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
