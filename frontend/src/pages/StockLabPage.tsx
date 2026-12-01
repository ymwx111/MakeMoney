import { useEffect, useState } from 'react'
import {
  Sparkles,
  Star,
  Newspaper,
  TrendingUp,
  TrendingDown,
  ShieldAlert,
} from 'lucide-react'
import { api, fmtPct, pctClass, ratingMeta, type StockOverview } from '../api/client'
import { KlineChart } from '../components/KlineChart'
import { StockSearchSelect } from '../components/StockSearchSelect'

interface Props {
  symbol: string
  onSelectSymbol: (symbol: string) => void
  onChanged: () => void
}

export function StockLabPage({ symbol, onSelectSymbol, onChanged }: Props) {
  const [overview, setOverview] = useState<StockOverview | null>(null)
  const [loading, setLoading] = useState(false)
  const [analyzing, setAnalyzing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadOverview = async (sym: string) => {
    setLoading(true)
    setError(null)
    try {
      const data = await api.getStockOverview(sym, 180)
      setOverview(data)
    } catch (e: any) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (symbol) loadOverview(symbol)
  }, [symbol])

  const handleAnalyze = async () => {
    if (!overview) return
    setAnalyzing(true)
    setError(null)
    try {
      await api.analyzeStock(overview.symbol, true)
      await loadOverview(overview.symbol)
      onChanged()
    } catch (e: any) {
      setError(e.message)
    } finally {
      setAnalyzing(false)
    }
  }

  const handleToggleWatchlist = async () => {
    if (!overview) return
    try {
      if (overview.in_watchlist) {
        await api.removeWatchlist(overview.symbol)
      } else {
        await api.addWatchlist({ symbol: overview.symbol, name: overview.name })
      }
      await loadOverview(overview.symbol)
      onChanged()
    } catch (e: any) {
      alert(e.message)
    }
  }

  const latestReport = overview?.reports?.[0] || null
  const ind = overview?.indicators || {}

  return (
    <div className="space-y-5">
      {/* Top Search & Stock Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <StockSearchSelect
          className="w-full max-w-md"
          placeholder="输入 A 股代码或简称（如 600206 / 有研新材）回车查询..."
          showSubmitButton
          clearOnSelect
          onSelect={(s) => onSelectSymbol(s.symbol)}
        />

        {overview && (
          <div className="flex items-center gap-2.5">
            <button
              onClick={handleToggleWatchlist}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3.5 py-2 text-sm font-medium transition ${
                overview.in_watchlist
                  ? 'border-amber-200 bg-amber-50 text-amber-800'
                  : 'border-zinc-200 bg-white text-zinc-700 hover:bg-zinc-50'
              }`}
            >
              <Star className={`h-4 w-4 ${overview.in_watchlist ? 'fill-amber-500 text-amber-500' : ''}`} />
              {overview.in_watchlist ? '已在自选' : '加入自选'}
            </button>
            <button
              onClick={handleAnalyze}
              disabled={analyzing}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#1D4ED8] px-4 py-2 text-sm font-medium text-white transition hover:bg-[#1E40AF] active:translate-y-[1px] disabled:opacity-60"
            >
              <Sparkles className="h-4 w-4" />
              {analyzing ? 'DeepSeek 投委会辩论中...' : '运行多智能体深度诊股'}
            </button>
          </div>
        )}
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</div>
      )}

      {loading && !overview ? (
        <div className="h-96 animate-pulse rounded-xl border border-zinc-200 bg-white" />
      ) : overview ? (
        <>
          {/* Stock Title + Key Deterministic Metrics */}
          <div className="rounded-xl border border-zinc-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.03)]">
            <div className="flex flex-wrap items-baseline justify-between gap-4 border-b border-zinc-100 pb-4">
              <div className="flex items-baseline gap-3">
                <h1 className="text-2xl font-semibold tracking-tight text-zinc-900">{overview.name}</h1>
                <span className="font-num text-sm text-zinc-400">{overview.symbol}</span>
                <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-zinc-600">
                  {ind.trend || '区间整理'}
                </span>
              </div>
              <div className="flex items-baseline gap-3">
                <span className={`font-num text-2xl font-semibold ${pctClass(ind.pct_chg)}`}>
                  ¥{Number(ind.close || overview.spot?.price || 0).toFixed(2)}
                </span>
                <span className={`font-num text-sm font-semibold ${pctClass(ind.pct_chg)}`}>
                  {fmtPct(ind.pct_chg)}
                </span>
              </div>
            </div>

            <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4 lg:grid-cols-8">
              {[
                { label: 'MACD', val: ind.macd_signal || '--' },
                { label: 'RSI(14)', val: ind.rsi14 ?? '--' },
                { label: '5日量比', val: ind.vol_ratio5 ?? '--' },
                { label: '换手率', val: ind.turnover !== undefined ? `${ind.turnover}%` : '--' },
                { label: '动态 PE', val: overview.spot?.pe_ttm ?? '--' },
                { label: '市净率 PB', val: overview.spot?.pb ?? '--' },
                { label: '20日支撑', val: ind.support_20d ? `¥${ind.support_20d}` : '--' },
                { label: '20日压力', val: ind.resistance_20d ? `¥${ind.resistance_20d}` : '--' },
              ].map((m) => (
                <div key={m.label}>
                  <div className="text-xs text-zinc-400">{m.label}</div>
                  <div className="font-num mt-1 text-sm font-semibold text-zinc-900">{m.val}</div>
                </div>
              ))}
            </div>
          </div>

          {/* Main Asymmetric Grid: Chart (7) + News (5) */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div className="rounded-xl border border-zinc-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.03)] lg:col-span-8">
              <KlineChart data={overview.kline} height={360} />
            </div>

            <div className="rounded-xl border border-zinc-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.03)] lg:col-span-4">
              <div className="mb-3 flex items-center gap-2">
                <Newspaper className="h-4 w-4 text-[#1D4ED8]" />
                <h2 className="text-sm font-semibold text-zinc-900">近期个股资讯与舆情</h2>
              </div>
              <div className="max-h-[340px] space-y-3 overflow-y-auto pr-1">
                {overview.news.length === 0 ? (
                  <p className="py-8 text-center text-xs text-zinc-400">暂无近期东方财富资讯</p>
                ) : (
                  overview.news.map((n, idx) => (
                    <div key={idx} className="border-b border-zinc-100 pb-2.5 last:border-none">
                      <div className="text-xs font-medium leading-snug text-zinc-900">{n.title}</div>
                      <div className="mt-1 flex items-center justify-between text-[11px] text-zinc-400">
                        <span>{n.source}</span>
                        <span className="font-num">{n.time}</span>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>

          {/* Multi-Agent Research Report Section */}
          <div className="rounded-xl border border-zinc-200 bg-white p-6 shadow-[0_1px_2px_rgba(15,23,42,0.03)]">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-100 pb-4">
              <div>
                <h2 className="text-base font-semibold text-zinc-900">多智能体投委会深度研报</h2>
                <p className="text-xs text-zinc-500">
                  技术面 / 基本面 / 舆情分析师 → 多空研究员对抗辩论 → 投资组合经理终审决议
                </p>
              </div>
              {latestReport && (
                <div className="flex items-center gap-2">
                  <span className="rounded-md bg-slate-100 px-2.5 py-1 font-num text-xs text-zinc-600">
                    模型：{latestReport.model_used}
                  </span>
                  <span
                    className={`rounded-md border px-2.5 py-1 text-xs font-semibold ${ratingMeta(latestReport.rating).cls}`}
                  >
                    {ratingMeta(latestReport.rating).label} · {latestReport.score} 分 (置信度 {latestReport.confidence}%)
                  </span>
                </div>
              )}
            </div>

            {!latestReport ? (
              <div className="py-12 text-center">
                <p className="text-sm text-zinc-500">尚未对该股票运行过 AI 投研分析</p>
                <button
                  onClick={handleAnalyze}
                  disabled={analyzing}
                  className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-[#1D4ED8] px-4 py-2 text-sm font-medium text-white hover:bg-[#1E40AF]"
                >
                  <Sparkles className="h-4 w-4" />
                  立即生成多智能体研报
                </button>
              </div>
            ) : (
              <div className="mt-5 space-y-5">
                {/* Executive Verdict Banner */}
                <div className="rounded-xl border border-blue-200/80 bg-blue-50/40 p-4">
                  <div className="text-xs font-semibold uppercase tracking-wide text-[#1D4ED8]">
                    投资组合经理最终决议
                  </div>
                  <p className="mt-1.5 text-sm leading-relaxed text-zinc-800">{latestReport.final_verdict}</p>
                  <div className="font-num mt-3 flex flex-wrap gap-5 border-t border-blue-100 pt-2.5 text-xs text-zinc-600">
                    <span>
                      建议方向：<strong className="text-zinc-900">{latestReport.suggested_action}</strong>
                    </span>
                    {latestReport.entry_price_low && latestReport.entry_price_high && (
                      <span>
                        参考区间：¥{latestReport.entry_price_low.toFixed(2)} ~ ¥{latestReport.entry_price_high.toFixed(2)}
                      </span>
                    )}
                    {latestReport.stop_loss_price && (
                      <span className="text-emerald-700">止损位：¥{latestReport.stop_loss_price.toFixed(2)}</span>
                    )}
                    {latestReport.take_profit_price && (
                      <span className="text-red-700">止盈目标：¥{latestReport.take_profit_price.toFixed(2)}</span>
                    )}
                    <span>建议仓位：{(latestReport.suggested_position_pct * 100).toFixed(0)}%</span>
                  </div>
                </div>

                {/* Analysts Row */}
                <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                  <div className="rounded-xl border border-zinc-200 bg-slate-50/50 p-4">
                    <div className="text-xs font-semibold text-zinc-700">技术面分析师</div>
                    <p className="mt-2 text-xs leading-relaxed text-zinc-600">{latestReport.technical_summary}</p>
                  </div>
                  <div className="rounded-xl border border-zinc-200 bg-slate-50/50 p-4">
                    <div className="text-xs font-semibold text-zinc-700">基本面分析师</div>
                    <p className="mt-2 text-xs leading-relaxed text-zinc-600">{latestReport.fundamental_summary}</p>
                  </div>
                  <div className="rounded-xl border border-zinc-200 bg-slate-50/50 p-4">
                    <div className="text-xs font-semibold text-zinc-700">资金与舆情分析师</div>
                    <p className="mt-2 text-xs leading-relaxed text-zinc-600">{latestReport.sentiment_summary}</p>
                  </div>
                </div>

                {/* Bull vs Bear Debate (A-Share Red Bull vs Green Bear) */}
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  <div className="rounded-xl border border-red-200/80 bg-red-50/30 p-4">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-red-700">
                      <TrendingUp className="h-4 w-4" />
                      多头研究员核心论据
                    </div>
                    <p className="mt-2 whitespace-pre-line text-xs leading-relaxed text-zinc-700">
                      {latestReport.bull_thesis}
                    </p>
                  </div>
                  <div className="rounded-xl border border-emerald-200/80 bg-emerald-50/30 p-4">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-emerald-700">
                      <TrendingDown className="h-4 w-4" />
                      空头风控研究员核心论据
                    </div>
                    <p className="mt-2 whitespace-pre-line text-xs leading-relaxed text-zinc-700">
                      {latestReport.bear_thesis}
                    </p>
                  </div>
                </div>

                {/* Risk Warnings */}
                <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50/50 px-3.5 py-2.5 text-xs text-amber-900">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                  <span>{latestReport.risk_warnings}</span>
                </div>
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  )
}
