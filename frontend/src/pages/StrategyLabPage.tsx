import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowUpRight, Info, LoaderCircle, Play, Radar, Sparkles, Sliders } from 'lucide-react'
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from 'recharts'
import { api, fmtPct, pctClass, type DeploymentInput, type ExecutionMode } from '../api/client'
import { MarkdownView } from '../components/MarkdownView'
import { StockSearchSelect } from '../components/StockSearchSelect'
import { useToast } from '../components/Toast'
import { WorkbenchDialog } from '../components/WorkbenchDialog'
import { fieldClass, primaryButton, secondaryButton } from '../components/workbenchStyles'
import type { StrategyFocus } from '../navigation'

const formatPercent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 })

function getParamTags(strategyId: string, params: Record<string, number> = {}) {
  const tags: string[] = []
  if (strategyId === 'dual_ma' && (params.fast_window != null || params.slow_window != null)) {
    tags.push(`MA${params.fast_window ?? 5}/${params.slow_window ?? 20}`)
  }
  if (params.stop_loss_pct != null) tags.push(`止损${formatPercent.format(params.stop_loss_pct)}`)
  if (params.take_profit_pct != null) tags.push(`止盈${formatPercent.format(params.take_profit_pct)}`)
  if (params.vol_ratio_min != null) tags.push(`量比≥${params.vol_ratio_min}`)
  if (params.rsi_buy != null) tags.push(`RSI买入 ${params.rsi_buy}`)
  if (params.rsi_sell != null) tags.push(`RSI卖出 ${params.rsi_sell}`)
  if (params.rsi_entry != null) tags.push(`RSI开仓 ${params.rsi_entry}`)
  if (params.rsi_exit != null) tags.push(`RSI离场 ${params.rsi_exit}`)
  return tags
}

export function StrategyLabPage({ focus, onOpenMonitor }: { focus?: StrategyFocus; onOpenMonitor: () => void }) {
  const { showToast } = useToast()
  const [templates, setTemplates] = useState<any[]>([])
  const [runs, setRuns] = useState<any[]>([])
  const [strategyId, setStrategyId] = useState(focus?.strategyId ?? 'dual_ma')
  const [symbol, setSymbol] = useState(focus?.symbol ?? '600519')
  const [stockName, setStockName] = useState(focus?.stockName ?? (focus?.symbol ? '' : '贵州茅台'))
  const [days, setDays] = useState(240)
  const [initialCapital, setInitialCapital] = useState(500000)
  const [stopLossPct, setStopLossPct] = useState(8)
  const [takeProfitPct, setTakeProfitPct] = useState<number | ''>(25)
  const [fastWindow, setFastWindow] = useState(5)
  const [slowWindow, setSlowWindow] = useState(20)
  const [running, setRunning] = useState(false)
  const [activeRun, setActiveRun] = useState<any | null>(null)
  const [deployOpen, setDeployOpen] = useState(false)
  const [deployBusy, setDeployBusy] = useState(false)
  const [deployError, setDeployError] = useState('')
  const [deployedRunId, setDeployedRunId] = useState<number>()
  const [allocatedCapital, setAllocatedCapital] = useState('100000')
  const [executionMode, setExecutionMode] = useState<ExecutionMode>('NOTIFY_ONLY')
  const [error, setError] = useState<string | null>(null)
  const [diagnoses, setDiagnoses] = useState<Record<number, { diagnosing: boolean; error?: string }>>({})
  const backtestRequest = useRef(0)

  const selectRun = useCallback((run: any) => {
    setActiveRun(run)
    if (run) {
      setSymbol(run.symbol)
      setStockName(run.stock_name)
      setStrategyId(run.strategy_id)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    api.getStrategyTemplates().then(({ templates }) => {
      if (!cancelled) setTemplates(templates)
    }).catch((e: Error) => {
      if (!cancelled) setError(e.message)
    })
    return () => { cancelled = true }
  }, [])

  useEffect(() => {
    let cancelled = false
    const requestAtLoad = backtestRequest.current
    if (focus) {
      setActiveRun(null)
      setError(null)
      if (focus.symbol !== undefined) {
        setSymbol(focus.symbol)
        setStockName(focus.stockName ?? '')
      } else if (focus.stockName !== undefined) {
        setStockName(focus.stockName)
      }
      if (focus.strategyId !== undefined) setStrategyId(focus.strategyId)
    }
    api.getBacktestRuns().then(({ items }) => {
      if (cancelled) return
      setRuns((current) => [...current, ...items.filter((item) => !current.some((run) => run.id === item.id))])
      if (requestAtLoad !== backtestRequest.current) return
      if (focus?.runId !== undefined) {
        const selected = items.find((run) => run.id === focus.runId)
        if (selected) selectRun(selected)
        else setError(`回测记录 #${focus.runId} 不在最近的历史记录中。`)
      } else if (!focus) {
        selectRun(items[0] ?? null)
      }
    }).catch((e: Error) => {
      if (!cancelled) setError(e.message)
    })
    return () => { cancelled = true }
  }, [focus, selectRun])

  const selectedTemplate = templates.find((template) => template.id === strategyId)
  const diagnosis = activeRun ? diagnoses[activeRun.id] : undefined

  const deploy = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!activeRun) return
    const payload: DeploymentInput = {
      symbol: activeRun.symbol,
      stock_name: activeRun.stock_name,
      strategy_id: activeRun.strategy_id,
      strategy_name: activeRun.strategy_name,
      params: activeRun.params ?? {},
      allocated_capital: Number(allocatedCapital),
      execution_mode: executionMode,
    }
    setDeployError('')
    setDeployBusy(true)
    try {
      await api.deployStrategy(payload)
      setDeployedRunId(activeRun.id)
      setDeployOpen(false)
      showToast('自动跟踪策略已部署', 'success')
    } catch (error) {
      setDeployError(error instanceof Error ? error.message : '部署策略失败')
    } finally {
      setDeployBusy(false)
    }
  }

  const diagnoseRun = async (runId: number) => {
    setDiagnoses((current) => ({ ...current, [runId]: { diagnosing: true } }))
    try {
      const res = await api.diagnoseBacktestRun(runId)
      setActiveRun((current: any) => current?.id === res.id ? { ...current, ai_diagnosis: res.ai_diagnosis } : current)
      setRuns((current) => current.map((run) => run.id === res.id ? { ...run, ai_diagnosis: res.ai_diagnosis } : run))
      setDiagnoses((current) => ({ ...current, [runId]: { diagnosing: false } }))
    } catch (error) {
      setDiagnoses((current) => ({
        ...current,
        [runId]: { diagnosing: false, error: error instanceof Error ? error.message : '策略诊断失败，请重试。' },
      }))
    }
  }

  const handleRunBacktest = async () => {
    backtestRequest.current++
    setRunning(true)
    setError(null)
    try {
      const res = await api.runBacktest({
        symbol,
        strategy_id: strategyId,
        days,
        initial_capital: initialCapital,
        params: {
          stop_loss_pct: stopLossPct / 100,
          ...(takeProfitPct === '' ? {} : { take_profit_pct: takeProfitPct / 100 }),
          ...(strategyId === 'dual_ma' ? { fast_window: fastWindow, slow_window: slowWindow } : {}),
        },
        run_ai_diagnosis: false,
      })
      selectRun(res)
      setRuns((current) => [res, ...current.filter((run) => run.id !== res.id)].slice(0, 30))
      void diagnoseRun(res.id)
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
              className="mt-1.5 w-full truncate rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            >
              {!selectedTemplate && (
                <option value={strategyId}>
                  {activeRun?.strategy_id === strategyId ? activeRun.strategy_name : strategyId}
                </option>
              )}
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
              className="font-num mt-1.5 w-full truncate rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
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
              className="inline-flex w-full items-center justify-center gap-1.5 whitespace-nowrap rounded-lg bg-[#1D4ED8] px-3 py-2 text-sm font-medium text-white hover:bg-[#1E40AF] disabled:opacity-60"
            >
              <Play className="h-4 w-4 shrink-0" />
              {running ? '回测中...' : '运行 A 股回测'}
            </button>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="text-xs font-medium text-zinc-600">
            初始本金 (¥)
            <select
              value={initialCapital}
              onChange={(e) => setInitialCapital(Number(e.target.value))}
              className="font-num mt-1.5 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            >
              <option value={100000}>10 万（¥100,000）</option>
              <option value={500000}>50 万（¥500,000）</option>
              <option value={1000000}>100 万（¥1,000,000）</option>
            </select>
          </label>
          <label className="text-xs font-medium text-zinc-600">
            止盈线 (%) · 可选
            <input
              type="number" min={0} value={takeProfitPct}
              onChange={(e) => setTakeProfitPct(e.target.value === '' ? '' : e.target.valueAsNumber)}
              className="font-num mt-1.5 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            />
          </label>
          {strategyId === 'dual_ma' && (
            <>
              <label className="text-xs font-medium text-zinc-600">
                快均线（交易日）
                <input
                  type="number" min={1} value={fastWindow} onChange={(e) => setFastWindow(Number(e.target.value))}
                  className="font-num mt-1.5 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
                />
              </label>
              <label className="text-xs font-medium text-zinc-600">
                慢均线（交易日）
                <input
                  type="number" min={1} value={slowWindow} onChange={(e) => setSlowWindow(Number(e.target.value))}
                  className="font-num mt-1.5 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
                />
              </label>
            </>
          )}
        </div>

        {selectedTemplate && (
          <p className="mt-3 text-xs text-zinc-500">
            策略说明：{selectedTemplate.description}
          </p>
        )}
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</div>
      )}

      {/* Active Backtest Result */}
      {activeRun && (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-zinc-200 bg-white px-4 py-3">
            <div>
              <h2 className="text-sm font-semibold">{activeRun.strategy_name} · 回测结果</h2>
              <p className="mt-1 text-xs text-zinc-500">{activeRun.stock_name} <span className="font-num">{activeRun.symbol}</span></p>
            </div>
            {deployedRunId === activeRun.id ? (
              <button type="button" className={secondaryButton} onClick={onOpenMonitor}>前往已部署自动策略 <ArrowUpRight size={15} strokeWidth={1.5} aria-hidden="true" /></button>
            ) : (
              <button type="button" className={primaryButton} onClick={() => {
                setAllocatedCapital('100000')
                setExecutionMode('NOTIFY_ONLY')
                setDeployError('')
                setDeployOpen(true)
              }}>
                <Radar size={16} strokeWidth={1.5} aria-hidden="true" /> 一键部署为自动跟踪策略
              </button>
            )}
          </div>
          {deployOpen && <WorkbenchDialog title="部署自动跟踪策略" busy={deployBusy} error={deployError} onClose={() => setDeployOpen(false)}>
            <p className="mb-3 text-sm text-zinc-600">{activeRun.strategy_name} · {activeRun.stock_name} <span className="font-num">{activeRun.symbol}</span></p>
            <form onSubmit={deploy} className="space-y-4">
              <fieldset disabled={deployBusy} className="space-y-4">
                <label className="block text-sm font-medium">分配资金（元）
                  <input required type="number" min="0.01" step="0.01" value={allocatedCapital} onChange={(event) => setAllocatedCapital(event.target.value)} className={`font-num ${fieldClass}`} />
                </label>
                <label className="block text-sm font-medium">执行模式
                  <select value={executionMode} onChange={(event) => setExecutionMode(event.target.value as ExecutionMode)} className={fieldClass}>
                    <option value="NOTIFY_ONLY">仅推送提醒（生成待确认提案）</option>
                    <option value="PAPER_AUTO">模拟全自动（通过风控后执行）</option>
                  </select>
                </label>
              </fieldset>
              <div className="flex justify-end gap-2">
                <button type="button" className={secondaryButton} disabled={deployBusy} onClick={() => setDeployOpen(false)}>取消</button>
                <button className={primaryButton} disabled={deployBusy}>{deployBusy ? '部署中…' : '确认部署'}</button>
              </div>
            </form>
          </WorkbenchDialog>}
          {activeRun.total_trades === 0 && (
            <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900" role="status">
              <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              该区间未产生任何成交（可能是初始本金不足以买入 1 手 100 股，或区间内未触发策略开仓条件）。
            </div>
          )}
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
                    净值收益率曲线：{activeRun.stock_name}（<span className="font-num">{activeRun.symbol}</span>） · {activeRun.strategy_name}
                  </h2>
                  <p className="font-num text-xs text-zinc-500">
                    {activeRun.start_date} ~ {activeRun.end_date} · 初始本金 ¥{activeRun.initial_capital.toLocaleString('zh-CN')}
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

            <div className="min-w-0 rounded-xl border border-blue-200/80 bg-white p-5 lg:col-span-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-900">
                  <Sparkles className="h-4 w-4 text-[#1D4ED8]" aria-hidden="true" />
                  DeepSeek 策略归因与优化诊断
                </h2>
                <button
                  onClick={() => void diagnoseRun(activeRun.id)}
                  disabled={diagnosis?.diagnosing}
                  className="rounded-lg border border-zinc-200 px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50 disabled:opacity-60"
                >
                  重新诊断
                </button>
              </div>
              <div className="mt-3 text-xs leading-relaxed text-zinc-700">
                {diagnosis?.diagnosing ? (
                  <p className="flex items-center gap-2 text-slate-600" role="status">
                    <LoaderCircle className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
                    DeepSeek 正在诊断…
                  </p>
                ) : (
                  <>
                    {diagnosis?.error && <p className="mb-2 text-red-700" role="alert">{diagnosis.error}</p>}
                    {activeRun.ai_diagnosis ? <MarkdownView text={activeRun.ai_diagnosis} /> : !diagnosis?.error && '暂无 AI 诊断内容'}
                  </>
                )}
              </div>
            </div>
          </div>

          {/* Trade Log Table */}
          <div className="rounded-xl border border-zinc-200 bg-white">
            <div className="border-b border-zinc-200 px-5 py-3 text-sm font-semibold text-zinc-900">
              逐笔回测成交记录（共 <span className="font-num">{(activeRun.trades || []).length}</span> 笔）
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
                      <td className={`font-num whitespace-nowrap px-3 py-2 text-right font-medium ${pctClass(t.pnl)}`}>
                        {t.pnl != null ? `${t.pnl < 0 ? '-' : '+'}¥${Math.abs(t.pnl).toLocaleString('zh-CN', { maximumFractionDigits: 0 })} (${fmtPct(t.pnl_pct)})` : '--'}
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
                onClick={() => selectRun(r)}
                aria-pressed={activeRun?.id === r.id}
                className={`flex w-full flex-wrap items-center justify-between gap-2 px-5 py-3 text-left text-xs hover:bg-slate-50 ${activeRun?.id === r.id ? 'bg-blue-50/60' : ''}`}
              >
                <div>
                  <span className="font-semibold text-zinc-900">{r.stock_name}（<span className="font-num">{r.symbol}</span>）</span>
                  <span className="ml-2 text-zinc-500">{r.strategy_name}</span>
                  <span className="font-num ml-2 text-zinc-400">
                    {r.start_date} ~ {r.end_date}
                  </span>
                  <span className="ml-2 inline-flex flex-wrap gap-1 align-middle">
                    {getParamTags(r.strategy_id, r.params).map((tag) => (
                      <span key={tag} className="font-num rounded bg-slate-100 px-1.5 py-0.5 text-slate-700">{tag}</span>
                    ))}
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
