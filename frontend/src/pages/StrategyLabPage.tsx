import { useEffect, useState } from 'react'
import { Play, Sparkles, Sliders } from 'lucide-react'
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from 'recharts'
import { api, fmtPct, pctClass } from '../api/client'
import { StockSearchSelect } from '../components/StockSearchSelect'

export function StrategyLabPage() {
  const [templates, setTemplates] = useState<any[]>([])
  const [runs, setRuns] = useState<any[]>([])
  const [strategyId, setStrategyId] = useState('dual_ma')
  const [symbol, setSymbol] = useState('600519')
  const [stockName, setStockName] = useState('贵州茅台')
  const [days, setDays] = useState(240)
  const [initialCapital, setInitialCapital] = useState(100000)
  const [stopLossPct, setStopLossPct] = useState(8)
  const [running, setRunning] = useState(false)
  const [activeRun, setActiveRun] = useState<any | null>(null)
  const [error, setError] = useState<string | null>(null)

  const loadData = async () => {
    const [t, r] = await Promise.all([api.getStrategyTemplates(), api.getBacktestRuns()])
    setTemplates(t.templates || [])
    setRuns(r.items || [])
    if (!activeRun && r.items?.length) {
      setActiveRun(r.items[0])
    }
  }

  useEffect(() => {
    loadData()
  }, [])

  const handleRunBacktest = async () => {
    setRunning(true)
    setError(null)
    try {
      const res = await api.runBacktest({
        symbol,
        strategy_id: strategyId,
        days,
        initial_capital: initialCapital,
        params: { stop_loss_pct: stopLossPct / 100 },
        run_ai_diagnosis: true,
      })
      setActiveRun(res)
      const r = await api.getBacktestRuns()
      setRuns(r.items || [])
    } catch (e: any) {
      setError(e.message)
    } finally {
      setRunning(false)
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-zinc-900">策略实验室（A 股合规回测 & AI 诊断）</h1>
        <p className="mt-0.5 text-sm text-zinc-500">
          内置 A 股 T+1、涨跌停一字板限制、100 股整手、万2.5佣金与卖出印花税，并由 DeepSeek 输出策略归因与调优建议
        </p>
      </div>

      {/* Config Panel */}
      <div className="rounded-xl border border-zinc-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.03)]">
        <div className="mb-4 flex items-center gap-2 text-sm font-semibold text-zinc-900">
          <Sliders className="h-4 w-4 text-[#1D4ED8]" />
          回测参数配置
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <div>
            <label className="block text-xs font-medium text-zinc-600">策略模板</label>
            <select
              value={strategyId}
              onChange={(e) => setStrategyId(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            >
              {templates.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name} ({t.category})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-xs font-medium text-zinc-600">A 股标的（代码 / 简称）</label>
            <StockSearchSelect
              className="mt-1.5"
              value={symbol}
              selectedName={stockName}
              clearOnSelect={false}
              placeholder="搜代码或简称（如 600206）"
              onSelect={(s) => {
                setSymbol(s.symbol)
                setStockName(s.name)
              }}
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-zinc-600">回测交易日数</label>
            <select
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
              className="font-num mt-1.5 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            >
              <option value={120}>近 120 交易日 (~半年)</option>
              <option value={240}>近 240 交易日 (~1年)</option>
              <option value={480}>近 480 交易日 (~2年)</option>
            </select>
          </div>

          <div>
            <label className="block text-xs font-medium text-zinc-600">硬止损线 (%)</label>
            <input
              type="number"
              min={2}
              max={25}
              value={stopLossPct}
              onChange={(e) => setStopLossPct(Number(e.target.value))}
              className="font-num mt-1.5 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            />
          </div>

          <div className="flex items-end">
            <button
              onClick={handleRunBacktest}
              disabled={running}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-[#1D4ED8] px-4 py-2 text-sm font-medium text-white hover:bg-[#1E40AF] disabled:opacity-60"
            >
              <Play className="h-4 w-4" />
              {running ? '回测与诊断中...' : '运行 A 股回测'}
            </button>
          </div>
        </div>

        {templates.find((t) => t.id === strategyId) && (
          <p className="mt-3 text-xs text-zinc-500">
            策略说明：{templates.find((t) => t.id === strategyId).description}
          </p>
        )}
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</div>
      )}

      {/* Active Backtest Result */}
      {activeRun && (
        <div className="space-y-6">
          {/* Metrics Strip */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
            {[
              { label: '策略总收益', val: fmtPct(activeRun.total_return_pct), cls: pctClass(activeRun.total_return_pct) },
              { label: '年化收益', val: fmtPct(activeRun.annual_return_pct), cls: pctClass(activeRun.annual_return_pct) },
              { label: '标的基准收益', val: fmtPct(activeRun.benchmark_return_pct), cls: pctClass(activeRun.benchmark_return_pct) },
              { label: '最大回撤', val: `-${activeRun.max_drawdown_pct}%`, cls: 'ashare-down' },
              { label: '夏普比率', val: String(activeRun.sharpe_ratio), cls: 'text-zinc-900' },
              { label: '胜率', val: `${activeRun.win_rate_pct}%`, cls: 'text-zinc-900' },
              { label: '盈亏比 / 次数', val: `${activeRun.profit_loss_ratio} (${activeRun.total_trades}笔)`, cls: 'text-zinc-900' },
            ].map((m) => (
              <div key={m.label} className="rounded-xl border border-zinc-200 bg-white p-3.5">
                <div className="text-xs text-zinc-400">{m.label}</div>
                <div className={`font-num mt-1.5 text-base font-semibold ${m.cls}`}>{m.val}</div>
              </div>
            ))}
          </div>

          {/* Equity Curve (7) + AI Diagnosis (5) */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div className="rounded-xl border border-zinc-200 bg-white p-5 lg:col-span-7">
              <div className="mb-3 flex items-center justify-between">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-900">
                    净值收益率曲线：{activeRun.stock_name}({activeRun.symbol}) · {activeRun.strategy_name}
                  </h2>
                  <p className="font-num text-xs text-zinc-400">
                    {activeRun.start_date} ~ {activeRun.end_date}
                  </p>
                </div>
                <div className="flex items-center gap-3 text-xs">
                  <span className="inline-flex items-center gap-1 text-[#1D4ED8]">
                    <span className="h-2 w-2 rounded-full bg-[#1D4ED8]" /> 策略收益%
                  </span>
                  <span className="inline-flex items-center gap-1 text-zinc-400">
                    <span className="h-2 w-2 rounded-full bg-zinc-400" /> 持有基准%
                  </span>
                </div>
              </div>
              <div className="h-72 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={activeRun.equity_curve || []}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#F1F5F9" />
                    <XAxis dataKey="date" tick={{ fontSize: 11, fill: '#71717A' }} minTickGap={30} />
                    <YAxis tick={{ fontSize: 11, fill: '#71717A' }} unit="%" />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: '#FFFFFF',
                        borderColor: '#E4E4E7',
                        borderRadius: '8px',
                        fontSize: '12px',
                      }}
                    />
                    <Line
                      type="monotone"
                      dataKey="return_pct"
                      name="策略收益(%)"
                      stroke="#1D4ED8"
                      strokeWidth={2}
                      dot={false}
                    />
                    <Line
                      type="monotone"
                      dataKey="benchmark_pct"
                      name="持有基准(%)"
                      stroke="#A1A1AA"
                      strokeWidth={1.5}
                      strokeDasharray="4 4"
                      dot={false}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="rounded-xl border border-blue-200/80 bg-white p-5 lg:col-span-5">
              <div className="flex items-center gap-2 text-sm font-semibold text-zinc-900">
                <Sparkles className="h-4 w-4 text-[#1D4ED8]" />
                DeepSeek 策略归因与优化诊断
              </div>
              <div className="mt-3 whitespace-pre-line text-xs leading-relaxed text-zinc-700">
                {activeRun.ai_diagnosis || '暂无 AI 诊断内容'}
              </div>
            </div>
          </div>

          {/* Trade Log Table */}
          <div className="rounded-xl border border-zinc-200 bg-white">
            <div className="border-b border-zinc-200 px-5 py-3 text-sm font-semibold text-zinc-900">
              逐笔回测成交记录（共 {(activeRun.trades || []).length} 笔）
            </div>
            <div className="max-h-72 overflow-y-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-zinc-200 bg-slate-50 text-zinc-500">
                    <th className="px-4 py-2">日期</th>
                    <th className="px-3 py-2">方向</th>
                    <th className="px-3 py-2 text-right">成交价</th>
                    <th className="px-3 py-2 text-right">股数</th>
                    <th className="px-3 py-2 text-right">手续费/税</th>
                    <th className="px-3 py-2 text-right">平仓盈亏</th>
                    <th className="px-4 py-2">触发原因</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-zinc-100">
                  {(activeRun.trades || []).map((t: any, idx: number) => (
                    <tr key={idx} className="hover:bg-slate-50/70">
                      <td className="font-num px-4 py-2 text-zinc-600">{t.date}</td>
                      <td className="px-3 py-2">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[11px] font-semibold ${
                            t.side === 'BUY' ? 'bg-red-50 text-red-700' : 'bg-emerald-50 text-emerald-700'
                          }`}
                        >
                          {t.side === 'BUY' ? '买入' : '卖出'}
                        </span>
                      </td>
                      <td className="font-num px-3 py-2 text-right">¥{Number(t.price).toFixed(2)}</td>
                      <td className="font-num px-3 py-2 text-right">{t.quantity}</td>
                      <td className="font-num px-3 py-2 text-right text-zinc-500">¥{Number(t.fee).toFixed(2)}</td>
                      <td className={`font-num px-3 py-2 text-right font-medium ${pctClass(t.pnl)}`}>
                        {t.pnl !== null && t.pnl !== undefined ? `${t.pnl >= 0 ? '+' : ''}¥${t.pnl.toFixed(0)} (${fmtPct(t.pnl_pct)})` : '--'}
                      </td>
                      <td className="px-4 py-2 text-zinc-600">{t.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* Historical Backtest Runs */}
      {runs.length > 0 && (
        <div className="rounded-xl border border-zinc-200 bg-white">
          <div className="border-b border-zinc-200 px-5 py-3 text-sm font-semibold text-zinc-900">历史回测记录</div>
          <div className="divide-y divide-zinc-100">
            {runs.slice(0, 8).map((r) => (
              <button
                key={r.id}
                onClick={() => setActiveRun(r)}
                className="flex w-full items-center justify-between px-5 py-3 text-left text-xs hover:bg-slate-50"
              >
                <div>
                  <span className="font-semibold text-zinc-900">{r.stock_name}({r.symbol})</span>
                  <span className="ml-2 text-zinc-500">{r.strategy_name}</span>
                  <span className="font-num ml-2 text-zinc-400">
                    {r.start_date} ~ {r.end_date}
                  </span>
                </div>
                <div className="font-num flex items-center gap-4">
                  <span className={`font-semibold ${pctClass(r.total_return_pct)}`}>
                    收益 {fmtPct(r.total_return_pct)}
                  </span>
                  <span className="text-zinc-500">夏普 {r.sharpe_ratio}</span>
                  <span className="text-emerald-700">回撤 -{r.max_drawdown_pct}%</span>
                </div>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
