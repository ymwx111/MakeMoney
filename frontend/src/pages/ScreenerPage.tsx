import { useEffect, useState } from 'react'
import { Filter, Sparkles, RefreshCw, ArrowUpRight, Plus, Check } from 'lucide-react'
import { api, fmtPct, pctClass } from '../api/client'
import { useToast } from '../components/Toast'

interface Props {
  onOpenStock: (symbol: string) => void
  onChanged: () => Promise<void>
  watchlistSymbols: Set<string>
}

const screenerStorageKey = 'makemoney_screener_state_v1'
const initialScreenerState = { selectedPreset: 'value_quality', candidates: [] as any[], aiPicks: [] as any[] }

function loadScreenerState(): typeof initialScreenerState {
  try {
    const saved = JSON.parse(sessionStorage.getItem(screenerStorageKey) ?? 'null')
    if (typeof saved?.selectedPreset === 'string' && Array.isArray(saved.candidates) && Array.isArray(saved.aiPicks)) {
      return saved
    }
  } catch {
    // Keep the screener usable if session storage is unavailable or unreadable.
  }
  return initialScreenerState
}

export function ScreenerPage({ onOpenStock, onChanged, watchlistSymbols }: Props) {
  const { showToast } = useToast()
  const [presets, setPresets] = useState<any[]>([])
  const [screenerState, setScreenerState] = useState(loadScreenerState)
  const { selectedPreset, candidates, aiPicks } = screenerState
  const [useAi, setUseAi] = useState(true)
  const [running, setRunning] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [addingWatch, setAddingWatch] = useState<string | null>(null)
  const [recData, setRecData] = useState<{ stats: any; items: any[] }>({
    stats: { total_count: 0, evaluated_after_t1: 0, win_rate_pct: 0, avg_return_pct: 0 },
    items: [],
  })

  const loadBase = async () => {
    const [p, r] = await Promise.all([api.getScreenerPresets(), api.getRecommendations()])
    setPresets(p.presets || [])
    setRecData(r)
  }

  useEffect(() => {
    loadBase()
  }, [])

  useEffect(() => {
    try {
      sessionStorage.setItem(screenerStorageKey, JSON.stringify(screenerState))
    } catch {
      // Results are still available in the current view.
    }
  }, [screenerState])

  const handleRunScreener = async () => {
    setRunning(true)
    try {
      const res = await api.runScreener({
        preset_id: selectedPreset,
        limit: 20,
        use_ai_ranking: useAi,
        save_recommendations: useAi,
        top_n: 5,
      })
      setScreenerState((current) => ({
        ...current,
        candidates: res.quant_candidates || [],
        aiPicks: res.ai_picks || [],
      }))
      const r = await api.getRecommendations()
      setRecData(r)
    } catch (error) {
      showToast(error instanceof Error ? error.message : '运行智能选股失败', 'error')
    } finally {
      setRunning(false)
    }
  }

  const handleRefreshReturns = async () => {
    setRefreshing(true)
    try {
      await api.refreshRecommendations()
      const r = await api.getRecommendations()
      setRecData(r)
    } finally {
      setRefreshing(false)
    }
  }

  const handleAddWatch = async (symbol: string, name: string) => {
    setAddingWatch(symbol)
    try {
      await api.addWatchlist({ symbol, name })
      await onChanged()
      showToast(`已将 ${name}（${symbol}）加入自选股`, 'success')
    } catch (error) {
      showToast(error instanceof Error ? error.message : '加入自选股失败', 'error')
    } finally {
      setAddingWatch(null)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-zinc-900">智能选股与推荐追踪</h1>
          <p className="mt-0.5 text-sm text-zinc-500">
            两阶段漏斗：A 股全市场量化初筛（0 Token 成本） → DeepSeek 排雷精选 → 自动追踪 T+1/T+5/T+20 真实胜率
          </p>
        </div>
        <button
          onClick={handleRunScreener}
          disabled={running}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#1D4ED8] px-4 py-2 text-sm font-medium text-white hover:bg-[#1E40AF] disabled:opacity-60"
        >
          <Sparkles className="h-4 w-4" />
          {running ? '正在扫描全市场...' : '执行两阶段智能选股'}
        </button>
      </div>

      {/* Preset Selector */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
        {presets.map((p) => (
          <button
            key={p.id}
            onClick={() => setScreenerState((current) => ({ ...current, selectedPreset: p.id }))}
            className={`rounded-xl border p-4 text-left transition ${
              selectedPreset === p.id
                ? 'border-[#1D4ED8] bg-blue-50/40 ring-1 ring-[#1D4ED8]'
                : 'border-zinc-200 bg-white hover:border-zinc-300'
            }`}
          >
            <div className="flex items-center gap-2 text-sm font-semibold text-zinc-900">
              <Filter className="h-4 w-4 text-[#1D4ED8]" />
              {p.name}
            </div>
            <p className="mt-1.5 text-xs leading-relaxed text-zinc-500">{p.description}</p>
          </button>
        ))}
      </div>

      <div className="flex items-center gap-2 text-xs text-zinc-600">
        <input
          id="useAi"
          type="checkbox"
          checked={useAi}
          onChange={(e) => setUseAi(e.target.checked)}
          className="h-4 w-4 rounded border-zinc-300 accent-[#1D4ED8]"
        />
        <label htmlFor="useAi">启用阶段二 DeepSeek AI 精选排雷，并自动记入下方“历史荐股胜率追踪账本”</label>
      </div>

      {/* AI Top Picks Result */}
      {aiPicks.length > 0 && (
        <div className="rounded-xl border border-blue-200 bg-white p-5">
          <h2 className="text-sm font-semibold text-zinc-900">本次 AI 精选推荐（Top {aiPicks.length}）</h2>
          <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
            {aiPicks.map((pick) => (
              <div
                key={pick.symbol}
                className="flex flex-col justify-between rounded-xl border border-zinc-200 bg-slate-50/50 p-4"
              >
                <div>
                  <div className="flex items-center justify-between">
                    <div className="flex items-baseline gap-2">
                      <span className="font-semibold text-zinc-900">{pick.name}</span>
                      <span className="font-num text-xs text-zinc-400">{pick.symbol}</span>
                    </div>
                    <span className="font-num rounded-md bg-red-50 px-2 py-0.5 text-xs font-semibold text-red-700">
                      AI 评分 {pick.ai_score}
                    </span>
                  </div>
                  <p className="mt-2 text-xs leading-relaxed text-zinc-700">{pick.reason}</p>
                  <p className="mt-1 text-[11px] text-amber-700">风险提示：{pick.risk_note}</p>
                </div>
                <div className="mt-3 flex items-center justify-between border-t border-zinc-200/70 pt-2.5">
                  <span className="font-num text-xs font-medium text-zinc-700">
                    推荐价 ¥{Number(pick.price || 0).toFixed(2)}
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => handleAddWatch(pick.symbol, pick.name)}
                      disabled={watchlistSymbols.has(pick.symbol) || addingWatch !== null}
                      className={`inline-flex items-center gap-1 whitespace-nowrap rounded-md border px-2 py-1 text-xs ${
                        watchlistSymbols.has(pick.symbol)
                          ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                          : 'border-zinc-200 bg-white text-zinc-700 hover:bg-zinc-50 disabled:opacity-60'
                      }`}
                    >
                      {watchlistSymbols.has(pick.symbol) ? (
                        <><Check className="h-3 w-3" aria-hidden="true" /> 已在自选</>
                      ) : (
                        <><Plus className="h-3 w-3" aria-hidden="true" /> {addingWatch === pick.symbol ? '添加中…' : '自选'}</>
                      )}
                    </button>
                    <button
                      onClick={() => onOpenStock(pick.symbol)}
                      className="inline-flex items-center gap-1 rounded-md bg-[#1D4ED8] px-2.5 py-1 text-xs text-white hover:bg-[#1E40AF]"
                    >
                      投研 <ArrowUpRight className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Stage 1 Quant Candidates Table */}
      {candidates.length > 0 && (
        <div className="rounded-xl border border-zinc-200 bg-white">
          <div className="border-b border-zinc-200 px-5 py-3 text-sm font-semibold text-zinc-900">
            阶段一量化初筛候选池（共 {candidates.length} 只）
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-zinc-200 bg-slate-50 text-zinc-500">
                  <th className="px-4 py-2.5">股票</th>
                  <th className="px-3 py-2.5 text-right">最新价</th>
                  <th className="px-3 py-2.5 text-right">涨跌幅</th>
                  <th className="px-3 py-2.5 text-right">市值(亿)</th>
                  <th className="px-3 py-2.5 text-right">PE(动)</th>
                  <th className="px-3 py-2.5 text-right">换手率</th>
                  <th className="px-3 py-2.5 text-right">量化分</th>
                  <th className="px-3 py-2.5">命中特征</th>
                  <th className="px-4 py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {candidates.map((c) => (
                  <tr key={c.symbol} className="hover:bg-slate-50/70">
                    <td className="px-4 py-2.5">
                      <span className="font-medium text-zinc-900">{c.name}</span>
                      <span className="font-num ml-1.5 text-zinc-400">{c.symbol}</span>
                    </td>
                    <td className="font-num px-3 py-2.5 text-right">¥{Number(c.price).toFixed(2)}</td>
                    <td className={`font-num px-3 py-2.5 text-right font-medium ${pctClass(c.change_pct)}`}>
                      {fmtPct(c.change_pct)}
                    </td>
                    <td className="font-num px-3 py-2.5 text-right">{c.mv_billion ?? '--'}</td>
                    <td className="font-num px-3 py-2.5 text-right">{c.pe_ttm ?? '--'}</td>
                    <td className="font-num px-3 py-2.5 text-right">{c.turnover_rate ?? '--'}%</td>
                    <td className="font-num px-3 py-2.5 text-right font-semibold text-[#1D4ED8]">{c.quant_score}</td>
                    <td className="px-3 py-2.5 text-zinc-500">{(c.match_reasons || []).join(' · ')}</td>
                    <td className="px-4 py-2.5 text-right">
                      <button
                        onClick={() => onOpenStock(c.symbol)}
                        className="font-medium text-[#1D4ED8] hover:underline"
                      >
                        详情
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Historical Recommendation Performance Ledger */}
      <div className="rounded-xl border border-zinc-200 bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200 px-5 py-3.5">
          <div>
            <h2 className="text-sm font-semibold text-zinc-900">历史荐股真实胜率追踪</h2>
            <p className="text-xs text-zinc-500">
              累计推荐 <strong className="font-num text-zinc-800">{recData.stats.total_count}</strong> 次 ·{' '}
              {recData.stats.evaluated_after_t1 > 0 ? (
                <>
                  胜率：<strong className="font-num text-zinc-800">{recData.stats.win_rate_pct}%</strong> ·{' '}
                  平均区间收益 <strong className={`font-num ${pctClass(recData.stats.avg_return_pct)}`}>{fmtPct(recData.stats.avg_return_pct)}</strong>
                </>
              ) : '胜率：待次日收盘统计'}
            </p>
          </div>
          <button
            onClick={handleRefreshReturns}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            刷新追踪收益
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-200 bg-slate-50 text-zinc-500">
                <th className="px-4 py-2.5">推荐日期</th>
                <th className="px-3 py-2.5">标的</th>
                <th className="px-3 py-2.5">策略主题</th>
                <th className="whitespace-nowrap px-3 py-2.5 text-right">AI评分</th>
                <th className="px-3 py-2.5">推荐理由</th>
                <th className="px-3 py-2.5 text-right">推荐价</th>
                <th className="px-3 py-2.5 text-right">最新价</th>
                <th className="px-3 py-2.5 text-right">T+1</th>
                <th className="px-3 py-2.5 text-right">T+5</th>
                <th className="px-3 py-2.5 text-right">T+20</th>
                <th className="px-4 py-2.5 text-right">累计收益</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-100">
              {recData.items.length === 0 ? (
                <tr>
                  <td colSpan={11} className="py-8 text-center text-zinc-400">
                    暂无历史推荐记录，点击上方“执行两阶段智能选股”即可开始自动追踪胜率
                  </td>
                </tr>
              ) : (
                recData.items.map((item) => (
                  <tr key={item.id} className="hover:bg-slate-50/70">
                    <td className="font-num px-4 py-2.5 text-zinc-500">{item.recommend_date}</td>
                    <td className="px-3 py-2.5">
                      <button
                        onClick={() => onOpenStock(item.symbol)}
                        className="font-medium text-zinc-900 hover:text-[#1D4ED8]"
                      >
                        {item.name} <span className="font-num text-zinc-400">{item.symbol}</span>
                      </button>
                    </td>
                    <td className="px-3 py-2.5 text-zinc-600">{item.strategy_tag}</td>
                    <td className="font-num px-3 py-2.5 text-right font-semibold text-zinc-800">{item.ai_score ?? '--'}</td>
                    <td className="px-3 py-2.5 text-zinc-600">
                      <span className="block max-w-48 truncate" title={item.reason}>{item.reason || '--'}</span>
                    </td>
                    <td className="font-num px-3 py-2.5 text-right">¥{Number(item.recommend_price).toFixed(2)}</td>
                    <td className="font-num px-3 py-2.5 text-right">
                      {item.latest_price ? `¥${Number(item.latest_price).toFixed(2)}` : '--'}
                    </td>
                    <td className={`font-num px-3 py-2.5 text-right ${pctClass(item.return_t1)}`}>
                      {item.return_t1 === null ? (
                        <span className="whitespace-nowrap rounded-full bg-slate-100 px-2 py-0.5 text-slate-600">待次日验证</span>
                      ) : fmtPct(item.return_t1)}
                    </td>
                    <td className={`font-num px-3 py-2.5 text-right ${pctClass(item.return_t5)}`}>{fmtPct(item.return_t5)}</td>
                    <td className={`font-num px-3 py-2.5 text-right ${pctClass(item.return_t20)}`}>{fmtPct(item.return_t20)}</td>
                    <td className={`font-num px-4 py-2.5 text-right font-semibold ${pctClass(item.return_t1 === null ? null : item.current_return_pct)}`}>
                      {item.return_t1 === null ? '--' : fmtPct(item.current_return_pct)}
                    </td>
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
