import { useState } from 'react'
import {
  Play,
  RefreshCw,
  ArrowUpRight,
  Check,
  X,
  Clock,
  ShieldCheck,
  AlertCircle,
} from 'lucide-react'
import { api, fmtPct, pctClass, ratingMeta, type DashboardData } from '../api/client'
import { RiskChecks } from '../components/RiskChecks'

interface Props {
  data: DashboardData | null
  loading: boolean
  onRefresh: () => void
  onOpenStock: (symbol: string) => void
  onNavigate: (tab: string) => void
}

export function DashboardPage({ data, loading, onRefresh, onOpenStock, onNavigate }: Props) {
  const [runningDaily, setRunningDaily] = useState(false)
  const [dailyMsg, setDailyMsg] = useState<string | null>(null)
  const [actionBusy, setActionBusy] = useState<number | null>(null)

  const handleRunDaily = async () => {
    setRunningDaily(true)
    setDailyMsg(null)
    try {
      const res = await api.runDailyAnalysis()
      setDailyMsg(res.summary || '每日自选股分析已完成')
      onRefresh()
    } catch (e: any) {
      setDailyMsg(`执行失败：${e.message}`)
    } finally {
      setRunningDaily(false)
    }
  }

  const handleConfirm = async (id: number) => {
    setActionBusy(id)
    try {
      await api.confirmProposal(id, { note: '驾驶舱人工一键确认' })
      onRefresh()
    } catch (e: any) {
      alert(e.message)
    } finally {
      setActionBusy(null)
    }
  }

  const handleReject = async (id: number) => {
    setActionBusy(id)
    try {
      await api.rejectProposal(id, '驾驶舱人工忽略')
      onRefresh()
    } catch (e: any) {
      alert(e.message)
    } finally {
      setActionBusy(null)
    }
  }

  if (loading && !data) {
    return (
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-4 md:grid-cols-5">
          {[...Array(5)].map((_, i) => (
            <div key={i} className="h-24 animate-pulse rounded-xl border border-zinc-200 bg-white" />
          ))}
        </div>
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <div className="h-96 animate-pulse rounded-xl border border-zinc-200 bg-white lg:col-span-8" />
          <div className="h-96 animate-pulse rounded-xl border border-zinc-200 bg-white lg:col-span-4" />
        </div>
      </div>
    )
  }

  if (!data) return null

  return (
    <div className="space-y-6">
      {/* Header action strip */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-zinc-900">今日投研驾驶舱</h1>
          <p className="mt-0.5 text-sm text-zinc-500">
            自动汇总 A 股核心指数、自选股多智能体诊股结论与待人工确认交易信号
          </p>
        </div>
        <div className="flex items-center gap-2.5">
          <button
            onClick={onRefresh}
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3.5 py-2 text-sm font-medium text-zinc-700 transition hover:bg-zinc-50 active:translate-y-[1px]"
          >
            <RefreshCw className="h-4 w-4" />
            刷新行情
          </button>
          <button
            onClick={handleRunDaily}
            disabled={runningDaily}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#1D4ED8] px-4 py-2 text-sm font-medium text-white transition hover:bg-[#1E40AF] active:translate-y-[1px] disabled:opacity-60"
          >
            <Play className="h-4 w-4" />
            {runningDaily ? '正在分析自选股...' : '运行今日自选股分析'}
          </button>
        </div>
      </div>

      {!data.llm_configured && (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-900">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 text-amber-600" />
            <span>
              当前未配置 <strong>DeepSeek API Key</strong>，系统正使用免费量化规则引擎预览模式。填入 Key 即可解锁多智能体多空辩论与 AI 策略诊断。
            </span>
          </div>
          <button
            onClick={() => onNavigate('settings')}
            className="shrink-0 rounded-lg border border-amber-300 bg-white px-3 py-1 text-xs font-medium text-amber-800 hover:bg-amber-50"
          >
            去配置 Key
          </button>
        </div>
      )}

      {dailyMsg && (
        <div className="rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-2.5 text-sm text-blue-900">
          {dailyMsg}
        </div>
      )}

      {/* Top Strip: A-Share Major Indices + Account Summary (Asymmetric 8:4) */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:col-span-8">
          {(data.indices.length > 0
            ? data.indices
            : [
                { symbol: '000001', name: '上证指数', price: 0, change: 0, change_pct: 0, volume: 0 },
                { symbol: '399001', name: '深证成指', price: 0, change: 0, change_pct: 0, volume: 0 },
                { symbol: '399006', name: '创业板指', price: 0, change: 0, change_pct: 0, volume: 0 },
                { symbol: '000300', name: '沪深300', price: 0, change: 0, change_pct: 0, volume: 0 },
              ]
          ).map((idx) => (
            <div
              key={idx.symbol}
              className="rounded-xl border border-zinc-200 bg-white p-4 shadow-[0_1px_2px_rgba(15,23,42,0.03)]"
            >
              <div className="flex items-center justify-between text-xs text-zinc-500">
                <span className="font-medium text-zinc-700">{idx.name}</span>
                <span className="font-num">{idx.symbol}</span>
              </div>
              <div className="font-num mt-2 text-lg font-semibold text-zinc-900">
                {idx.price > 0 ? idx.price.toFixed(2) : '--'}
              </div>
              <div className={`font-num mt-1 text-xs font-medium ${pctClass(idx.change_pct)}`}>
                {idx.price > 0 ? `${fmtPct(idx.change_pct)} (${idx.change >= 0 ? '+' : ''}${idx.change.toFixed(2)})` : '点击刷新获取'}
              </div>
            </div>
          ))}
        </div>

        {/* Account Asset Card */}
        <div className="rounded-xl border border-zinc-200 bg-white p-4 shadow-[0_1px_2px_rgba(15,23,42,0.03)] lg:col-span-4">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-zinc-500">{data.account.account_name}</span>
            <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-zinc-600">
              仓位 {data.account.position_ratio_pct}%
            </span>
          </div>
          <div className="mt-2 flex items-baseline justify-between">
            <div className="font-num text-2xl font-semibold text-zinc-900">
              ¥{data.account.total_equity.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </div>
            <div className={`font-num text-sm font-semibold ${pctClass(data.account.total_pnl)}`}>
              {fmtPct(data.account.total_pnl_pct)}
            </div>
          </div>
          <div className="mt-2 flex items-center justify-between border-t border-zinc-100 pt-2 text-xs text-zinc-500">
            <span>
              可用现金 <strong className="font-num text-zinc-800">¥{data.account.cash.toLocaleString('zh-CN', { maximumFractionDigits: 0 })}</strong>
            </span>
            <span>
              持仓市值 <strong className="font-num text-zinc-800">¥{data.account.market_value.toLocaleString('zh-CN', { maximumFractionDigits: 0 })}</strong>
            </span>
          </div>
        </div>
      </div>

      {/* Main 8:4 Split */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left 8 cols: Watchlist Daily AI Analysis Table */}
        <div className="rounded-xl border border-zinc-200 bg-white shadow-[0_1px_2px_rgba(15,23,42,0.03)] lg:col-span-8">
          <div className="flex items-center justify-between border-b border-zinc-200 px-5 py-3.5">
            <div>
              <h2 className="text-sm font-semibold text-zinc-900">自选股今日 AI 诊股</h2>
              <p className="text-xs text-zinc-500">点击任意标的进入投研室查看 K 线与多空辩论详情</p>
            </div>
            <button
              onClick={() => onNavigate('stock-lab')}
              className="text-xs font-medium text-[#1D4ED8] hover:underline"
            >
              管理自选股 →
            </button>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-zinc-200 bg-slate-50/70 text-xs font-medium text-zinc-500">
                  <th className="px-5 py-2.5">股票 / 代码</th>
                  <th className="px-3 py-2.5 text-right">最新价</th>
                  <th className="px-3 py-2.5 text-right">涨跌幅</th>
                  <th className="px-3 py-2.5">AI 综合评级</th>
                  <th className="px-3 py-2.5">核心结论</th>
                  <th className="px-4 py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {data.watchlist.map((row) => {
                  const r = row.latest_report
                  const rm = ratingMeta(r?.rating)
                  return (
                    <tr
                      key={row.symbol}
                      className="transition hover:bg-slate-50/70"
                    >
                      <td className="px-5 py-3">
                        <div className="font-medium text-zinc-900">{row.name}</div>
                        <div className="font-num text-xs text-zinc-400">
                          {row.symbol} {row.industry ? `· ${row.industry}` : ''}
                        </div>
                      </td>
                      <td className="font-num px-3 py-3 text-right font-medium text-zinc-900">
                        {row.price > 0 ? `¥${row.price.toFixed(2)}` : '--'}
                      </td>
                      <td className={`font-num px-3 py-3 text-right font-medium ${pctClass(row.change_pct)}`}>
                        {row.price > 0 ? fmtPct(row.change_pct) : '--'}
                      </td>
                      <td className="px-3 py-3">
                        {r ? (
                          <span className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium ${rm.cls}`}>
                            {rm.label}
                            <span className="font-num opacity-80">{r.score}</span>
                          </span>
                        ) : (
                          <span className="text-xs text-zinc-400">待分析</span>
                        )}
                      </td>
                      <td className="max-w-xs truncate px-3 py-3 text-xs text-zinc-600">
                        {r ? r.final_verdict : '点击右上角“运行今日自选股分析”生成报告'}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <button
                          onClick={() => onOpenStock(row.symbol)}
                          className="inline-flex items-center gap-1 rounded-md border border-zinc-200 bg-white px-2.5 py-1 text-xs font-medium text-zinc-700 hover:border-blue-300 hover:text-[#1D4ED8]"
                        >
                          投研
                          <ArrowUpRight className="h-3.5 w-3.5" />
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {data.scheduler_logs.length > 0 && (
            <div className="border-t border-zinc-100 bg-slate-50/50 px-5 py-2.5 text-xs text-zinc-500">
              <div className="flex items-center gap-1.5">
                <Clock className="h-3.5 w-3.5 text-zinc-400" />
                <span>最近调度：{data.scheduler_logs[0].summary}</span>
              </div>
            </div>
          )}
        </div>

        {/* Right 4 cols: Pending Human-Confirmation Trade Signals */}
        <div className="rounded-xl border border-zinc-200 bg-white shadow-[0_1px_2px_rgba(15,23,42,0.03)] lg:col-span-4">
          <div className="flex items-center justify-between border-b border-zinc-200 px-5 py-3.5">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-[#1D4ED8]" />
              <h2 className="text-sm font-semibold text-zinc-900">待人工确认交易信号</h2>
            </div>
            <span className="font-num rounded-full bg-blue-50 px-2 py-0.5 text-xs font-semibold text-[#1D4ED8]">
              {data.pending_proposals.length}
            </span>
          </div>

          <div className="divide-y divide-zinc-100 p-4">
            {data.pending_proposals.length === 0 ? (
              <div className="py-10 text-center text-sm text-zinc-400">
                暂无待确认信号
                <p className="mt-1 text-xs">运行每日分析或在个股投研室生成交易提案</p>
              </div>
            ) : (
              data.pending_proposals.map((p) => (
                <div key={p.id} className="space-y-3 py-3 first:pt-0 last:pb-0">
                  <div className="flex items-start justify-between">
                    <div>
                      <div className="flex items-center gap-2">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[11px] font-semibold ${
                            p.side === 'BUY'
                              ? 'bg-red-50 text-red-700'
                              : 'bg-emerald-50 text-emerald-700'
                          }`}
                        >
                          {p.side === 'BUY' ? '建议买入' : '建议卖出'}
                        </span>
                        <span className="font-semibold text-zinc-900">{p.name}</span>
                        <span className="font-num text-xs text-zinc-400">{p.symbol}</span>
                      </div>
                      <div className="font-num mt-1 text-xs text-zinc-600">
                        参考价 ¥{p.suggested_price.toFixed(2)} · 拟 {p.suggested_quantity} 股
                        {p.stop_loss_price ? ` · 止损 ¥${p.stop_loss_price.toFixed(2)}` : ''}
                      </div>
                    </div>
                  </div>

                  <p className="line-clamp-3 text-xs leading-relaxed text-zinc-600">{p.rationale}</p>

                  <RiskChecks checks={p.risk_checks} />

                  <div className="flex items-center gap-2 pt-1">
                    <button
                      onClick={() => handleConfirm(p.id)}
                      disabled={actionBusy === p.id || !p.risk_passed}
                      className="inline-flex flex-1 items-center justify-center gap-1 rounded-lg bg-[#1D4ED8] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#1E40AF] disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <Check className="h-3.5 w-3.5" />
                      {p.risk_passed ? '确认执行' : '风控拦截'}
                    </button>
                    <button
                      onClick={() => handleReject(p.id)}
                      disabled={actionBusy === p.id}
                      className="inline-flex items-center justify-center gap-1 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-600 hover:bg-zinc-50"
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
      </div>
    </div>
  )
}
