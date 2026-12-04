import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  Sparkles,
  Star,
  Newspaper,
  TrendingUp,
  TrendingDown,
  ShieldAlert,
  X,
  BellPlus,
} from 'lucide-react'
import { api, fmtChinaTime, fmtPct, fmtYuan, pctClass, ratingMeta, type AccountSummary, type GuardianHolding, type JournalMemory, type StockOverview, type TradeProposal, type WatchlistRow } from '../api/client'
import { KlineChart } from '../components/KlineChart'
import { RiskChecks } from '../components/RiskChecks'
import { StockSearchSelect, type SelectedStock } from '../components/StockSearchSelect'
import { useToast } from '../components/Toast'
import { MonitorRuleDialog } from '../components/MonitorRuleDialog'
import { panelClass, secondaryButton } from '../components/workbenchStyles'
import { humanizeStatusText, riskDomainLabel, riskEvidenceStatus } from '../humanize'

interface Props {
  symbol: string
  stockName?: string
  embedded?: boolean
  watchlist: (Pick<WatchlistRow, 'symbol' | 'name'> & Partial<Pick<WatchlistRow, 'change_pct'>>)[]
  watchlistSymbols: Set<string>
  account: AccountSummary | undefined
  guardianAccountId?: number
  onSelectSymbol: (symbol: string) => void
  onChanged: () => Promise<void>
  onMonitorChanged: () => void
}

const actionLabels: Record<string, string> = {
  BUY: '建议买入',
  HOLD: '中性持有 / 观望',
  SELL: '建议卖出',
}

function StockGuardianContext({ accountId, symbol }: { accountId: number; symbol: string }) {
  const [holding, setHolding] = useState<GuardianHolding | null>()
  const [memories, setMemories] = useState<JournalMemory[]>()
  const [errors, setErrors] = useState<string[]>([])

  useEffect(() => {
    const controller = new AbortController()
    const code = symbol.match(/\d{6}/)?.[0] ?? symbol
    void Promise.allSettled([
      api.getGuardianOverview(accountId, controller.signal),
      api.listJournal(controller.signal, { account_id: accountId, symbol: code }),
    ]).then(([overview, journal]) => {
      if (controller.signal.aborted) return
      const failed: string[] = []
      if (overview.status === 'fulfilled') setHolding(overview.value.holdings.find((row) => row.symbol === code) ?? null)
      else failed.push('持仓与风险证据')
      if (journal.status === 'fulfilled') setMemories(journal.value.slice(0, 3))
      else failed.push('交易记忆')
      setErrors(failed)
    })
    return () => controller.abort()
  }, [accountId, symbol])

  return <section aria-label="守护账户标的档案" className={`space-y-3 p-4 ${panelClass}`}>
    <header className="flex flex-wrap items-center gap-2">
      <h2 className="text-sm font-semibold">守护账户标的档案</h2>
      <span className="font-num text-xs text-zinc-600">{symbol}</span>
    </header>
    {errors.length > 0 && <p role="status" className="text-sm text-amber-800">{errors.join('、')}暂时无法读取。</p>}
    {holding === undefined && !errors.includes('持仓与风险证据') && <p className="text-xs text-zinc-600">正在读取本地持仓与风险证据…</p>}
    {holding === null && <p className="text-xs text-zinc-600">该标的暂无本地持仓。</p>}
    {holding && <>
      <p className="font-num text-sm text-zinc-700">
        {holding.name || holding.symbol} · 持有 {holding.quantity ?? '—'} 股 · 成本 {fmtYuan(holding.avg_cost == null ? null : Number(holding.avg_cost))}
        {holding.quote_as_of && <> · 行情 <time dateTime={holding.quote_as_of}>{fmtChinaTime(holding.quote_as_of)}</time></>}
      </p>
      <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
        {holding.risk.map((item) => {
          const status = riskEvidenceStatus(item)
          return <li key={item.domain} className="rounded-lg border border-zinc-200 bg-slate-50 px-2.5 py-2 text-xs">
            <p className="flex flex-wrap items-center gap-1.5 font-medium">{riskDomainLabel(item.domain)}
              <span className={status.tone === 'warning' ? 'text-amber-800' : 'text-zinc-600'}>{status.label}</span>
            </p>
            {item.fetch_id != null && <p className="mt-1 break-words text-zinc-600">{humanizeStatusText(item.verdict)}</p>}
            {item.as_of && <time dateTime={item.as_of} className="font-num mt-1 block text-zinc-600">{fmtChinaTime(item.as_of)}</time>}
            {item.events.slice(0, 2).map((entry) => <div key={entry.id} className="mt-1 break-words">
              {entry.source_url && /^https?:\/\//i.test(entry.source_url)
                ? <a href={entry.source_url} target="_blank" rel="noreferrer" className="text-[#1D4ED8] underline">{entry.title}</a>
                : <span className="text-zinc-700">{entry.title}</span>}
            </div>)}
          </li>
        })}
      </ul>
    </>}
    {memories && <div className="border-t border-zinc-200 pt-3">
      <h3 className="text-xs font-semibold text-zinc-700">标的交易记忆</h3>
      {memories.length ? <ul className="mt-2 space-y-2 text-xs text-zinc-700">
        {memories.map((item) => <li key={item.id} className="min-w-0 break-words">
          <strong>{item.title}</strong> <span className="font-num text-zinc-600">#{item.id}</span>
          <p className="mt-0.5 line-clamp-2">{item.content}</p>
        </li>)}
      </ul> : <p className="mt-1 text-xs text-zinc-600">暂无该标的交易记忆。</p>}
    </div>}
  </section>
}

function parseThesisItems(raw: string): string[] {
  let text = raw.trim()
  if (text.startsWith('[') && text.endsWith(']')) {
    const body = text.slice(1, -1)
    const literal = /'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"/g
    const items = [...body.matchAll(literal)]
    if (/^\s*(?:(?:\0\s*,\s*)*\0\s*,?)?\s*$/.test(body.replace(literal, '\0'))) {
      const escapes: Record<string, string> = { n: '\n', r: '\r', t: '\t', '\\': '\\', "'": "'", '"': '"' }
      text = items.map(([item]) => item.slice(1, -1).replace(/\\([nrt\\'"])/g, (_, escaped) => escapes[escaped])).join('\n')
    }
  }
  return text.split(/\r?\n/).map((line) => line.trim().replace(/^(?:\d+[.)、．）]\s*|[-*]\s+)/, '')).filter(Boolean)
}

export function StockLabPage({ symbol, stockName, embedded, watchlist, watchlistSymbols, account, guardianAccountId, onSelectSymbol, onChanged, onMonitorChanged }: Props) {
  const { showToast } = useToast()
  const [stockData, setStockData] = useState<(StockOverview & { requestedSymbol: string }) | null>(null)
  const [loading, setLoading] = useState(false)
  const [analyzing, setAnalyzing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [watchlistBusy, setWatchlistBusy] = useState(false)
  const [monitorStock, setMonitorStock] = useState<SelectedStock>()
  const [buyPrice, setBuyPrice] = useState('')
  const [buyQuantity, setBuyQuantity] = useState('100')
  const [buyBusy, setBuyBusy] = useState(false)
  const [buyProposal, setBuyProposal] = useState<TradeProposal | null>(null)
  const [buyError, setBuyError] = useState('')
  const buyDialog = useRef<HTMLDialogElement>(null)
  const overview = stockData?.requestedSymbol === symbol ? stockData : null
  const activeSymbol = overview?.symbol ?? symbol
  const activeName = overview?.name || stockName || watchlist.find(item => item.symbol === symbol)?.name || symbol
  const inWatchlist = watchlistSymbols.has(activeSymbol)
  const ind = overview?.indicators || {}
  const spotPrice = Number(overview?.spot?.price)
  const latestPrice = spotPrice > 0 ? spotPrice : Number(ind.close)
  const changePct = (spotPrice > 0 ? overview?.spot?.change_pct : undefined) ?? ind.pct_chg
  const price = Number(buyPrice)
  const quantity = Number(buyQuantity)
  const amount = price * quantity
  const validBuy = price > 0 && Number.isFinite(amount) && quantity >= 100 && quantity % 100 === 0
  const holding = account?.positions.find((position) => position.symbol === activeSymbol)
  const positionPct = account && validBuy
    ? ((holding?.market_value ?? 0) + amount) / Math.max(1, account.total_equity) * 100
    : undefined

  useEffect(() => {
    const controller = new AbortController()
    if (!symbol) return
    setLoading(true)
    setError(null)
    api.getStockOverview(symbol, 180, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setStockData({ ...data, requestedSymbol: symbol }) })
      .catch((error) => { if (!controller.signal.aborted) setError(error instanceof Error ? error.message : '获取个股行情失败') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [symbol])

  const handleAnalyze = async () => {
    if (!overview) return
    setAnalyzing(true)
    setError(null)
    try {
      const { report } = await api.analyzeStock(overview.symbol, true)
      setStockData((current) => current?.symbol === report.symbol
        ? { ...current, reports: [report, ...current.reports.filter((item) => item.id !== report.id)].slice(0, 5) }
        : current)
      onChanged()
    } catch (error) {
      showToast(error instanceof Error ? error.message : '深度诊股失败', 'error')
    } finally {
      setAnalyzing(false)
    }
  }

  const handleToggleWatchlist = async () => {
    setWatchlistBusy(true)
    try {
      if (inWatchlist) {
        await api.removeWatchlist(activeSymbol)
      } else {
        await api.addWatchlist({ symbol: activeSymbol, name: activeName })
      }
      await onChanged()
      showToast(`已将 ${activeName} ${inWatchlist ? '移出' : '加入'}自选股`, 'success')
    } catch (error) {
      showToast(error instanceof Error ? error.message : '更新自选股失败', 'error')
    } finally {
      setWatchlistBusy(false)
    }
  }

  const openBuyDialog = () => {
    setBuyPrice(latestPrice > 0 ? latestPrice.toFixed(2) : '')
    setBuyQuantity('100')
    setBuyProposal(null)
    setBuyError('')
    buyDialog.current?.showModal()
  }

  const handleBuy = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!overview || !validBuy || buyBusy || buyProposal?.risk_passed === false) return

    setBuyBusy(true)
    setBuyError('')
    let proposal = buyProposal
    try {
      if (!proposal) {
        proposal = await api.createProposal({
          symbol: overview.symbol,
          name: overview.name,
          side: 'BUY',
          price,
          quantity,
          rationale: '个股投研室模拟买入',
          source: 'MANUAL',
        })
        setBuyProposal(proposal)
      }
      if (!proposal.risk_passed) return

      await api.confirmProposal(proposal.id, { note: '个股投研室确认模拟买入' })
      buyDialog.current?.close()
      showToast(`已模拟买入 ${overview.name} ${quantity} 股`, 'success')
    } catch (error) {
      setBuyError(error instanceof Error ? error.message : '模拟买入失败')
    } finally {
      if (proposal) void onChanged()
      setBuyBusy(false)
    }
  }

  const latestReport = overview?.reports?.[0] || null
  const createdAt = latestReport?.created_at
  const reportDate = createdAt
    ? new Date(/(?:Z|[+-]\d{2}:\d{2})$/i.test(createdAt) ? createdAt : createdAt + 'Z')
    : null

  return (
    <div className="space-y-5">
      {/* Top Search & Stock Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        {!embedded && <StockSearchSelect
          className="w-full max-w-md"
          placeholder="搜代码或简称（如 600206 / 有研新材）"
          showSubmitButton
          clearOnSelect
          onSelect={(s) => onSelectSymbol(s.symbol)}
        />}

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              onClick={handleToggleWatchlist}
              title={inWatchlist ? '移出自选' : '加入自选'}
              disabled={watchlistBusy}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3.5 py-2 text-sm font-medium transition disabled:opacity-60 ${
                inWatchlist
                  ? 'border-amber-200 bg-amber-50 text-amber-800'
                  : 'border-zinc-200 bg-white text-zinc-700 hover:bg-zinc-50'
              }`}
            >
              <Star className={`h-4 w-4 ${inWatchlist ? 'fill-amber-500 text-amber-500' : ''}`} />
              {inWatchlist ? '已在自选' : '加入自选'}
            </button>
            <button
              onClick={openBuyDialog}
              disabled={!overview}
              className="rounded-lg border border-blue-200 bg-white px-3.5 py-2 text-sm font-medium text-[#1D4ED8] transition hover:bg-blue-50 disabled:opacity-50"
            >
              模拟买入
            </button>
            <button type="button" className={secondaryButton}
              onClick={() => setMonitorStock({ symbol: activeSymbol, name: activeName, price: latestPrice > 0 ? latestPrice : undefined })}>
              <BellPlus size={16} strokeWidth={1.5} aria-hidden="true" /> 设条件单
            </button>
            <button
              onClick={handleAnalyze}
              disabled={analyzing || !overview}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#1D4ED8] px-4 py-2 text-sm font-medium text-white transition hover:bg-[#1E40AF] active:translate-y-[1px] disabled:opacity-60"
            >
              <Sparkles className="h-4 w-4" />
              {analyzing ? 'AI 投委会分析中…' : '运行多智能体深度诊股'}
            </button>
          </div>
      </div>

      {monitorStock && <MonitorRuleDialog initialStock={monitorStock} onClose={() => setMonitorStock(undefined)} onCreated={() => {
        setMonitorStock(undefined)
        onMonitorChanged()
      }} />}

      {error && (
        <div role="status" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <span className="font-num font-semibold">{symbol}</span> 行情暂不可用 · {error}
        </div>
      )}

      {!embedded && <div role="group" aria-label="自选股快捷切换" className="flex min-w-0 items-center gap-3 rounded-xl border border-zinc-200 bg-white px-3 py-2">
        <span className="shrink-0 text-xs font-semibold text-zinc-600">自选股快捷切换</span>
        <div className="flex min-w-0 items-center gap-1.5 overflow-x-auto p-1">
          {watchlist.length === 0 && <span className="whitespace-nowrap text-xs text-zinc-500">暂无自选股</span>}
          {watchlist.map((item) => (
            <button
              key={item.symbol}
              onClick={() => onSelectSymbol(item.symbol)}
              aria-pressed={item.symbol === activeSymbol}
              className={`inline-flex shrink-0 items-center gap-2 whitespace-nowrap rounded-full border px-2.5 py-1 text-xs font-medium ${
                item.symbol === activeSymbol
                  ? 'border-[#1D4ED8] bg-blue-50 text-[#1D4ED8]'
                  : 'border-zinc-200 bg-white text-zinc-700 hover:border-blue-300'
              }`}
            >
              {item.name}
              {item.change_pct != null && <span className={`font-num ${pctClass(item.change_pct)}`}>{fmtPct(item.change_pct)}</span>}
            </button>
          ))}
        </div>
      </div>}

      {!embedded && guardianAccountId !== undefined && <StockGuardianContext key={`${guardianAccountId}:${activeSymbol}`} accountId={guardianAccountId} symbol={activeSymbol} />}

      {loading && !overview ? (
        <div className="h-96 animate-pulse rounded-xl border border-zinc-200 bg-white" />
      ) : overview ? (
        <>
          <dialog
            ref={buyDialog}
            aria-labelledby="quick-buy-title"
            onCancel={(event) => { if (buyBusy) event.preventDefault() }}
            className="m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-md overflow-y-auto rounded-xl border border-zinc-200 bg-white p-5 text-zinc-900 shadow-xl backdrop:bg-slate-900/35"
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 id="quick-buy-title" className="text-base font-semibold">虚拟模拟买入（不涉及真实资金）</h2>
                <p className="mt-1 text-sm text-zinc-600">
                  {overview.name} <span className="font-num text-xs text-zinc-500">{overview.symbol}</span>
                </p>
              </div>
              <button
                type="button"
                onClick={() => buyDialog.current?.close()}
                disabled={buyBusy}
                aria-label="关闭模拟买入"
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-zinc-500 hover:bg-slate-100 hover:text-zinc-900 disabled:opacity-50"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            <form onSubmit={handleBuy} className="mt-4 space-y-4">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="text-xs font-medium text-zinc-600">
                  模拟买入价（元）
                  <input
                    autoFocus
                    type="number"
                    min="0.01"
                    step="0.01"
                    required
                    disabled={buyBusy}
                    value={buyPrice}
                    onChange={(event) => {
                      setBuyPrice(event.target.value)
                      setBuyProposal(null)
                      setBuyError('')
                    }}
                    className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm text-zinc-900 focus:border-[#1D4ED8] focus:outline-none focus:ring-2 focus:ring-blue-600/15"
                  />
                  <span className="font-num mt-1 block font-normal text-zinc-500">最新价 {latestPrice > 0 ? `¥${latestPrice.toFixed(2)}` : '--'}</span>
                </label>
                <label className="text-xs font-medium text-zinc-600">
                  买入数量（股）
                  <input
                    type="number"
                    min="100"
                    step="100"
                    required
                    disabled={buyBusy}
                    value={buyQuantity}
                    onChange={(event) => {
                      setBuyQuantity(event.target.value)
                      setBuyProposal(null)
                      setBuyError('')
                    }}
                    className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm text-zinc-900 focus:border-[#1D4ED8] focus:outline-none focus:ring-2 focus:ring-blue-600/15"
                  />
                  <span className="font-num mt-1 block font-normal text-zinc-500">每手 100 股，按整手买入</span>
                </label>
              </div>

              <dl className="grid grid-cols-2 gap-3 rounded-lg border border-zinc-200 bg-slate-50 px-3 py-2.5">
                <div>
                  <dt className="text-xs text-zinc-600">预估金额（未含费用）</dt>
                  <dd className="font-num mt-1 text-sm font-semibold">
                    {validBuy ? `¥${amount.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '--'}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-zinc-600">买入后单股仓位</dt>
                  <dd className="font-num mt-1 text-sm font-semibold">{fmtPct(positionPct, false)}</dd>
                </div>
              </dl>

              {buyProposal?.risk_passed === false && (
                <div role="alert" className="space-y-2">
                  <p className="text-sm font-medium text-red-700">模拟买入被风控拦截</p>
                  <RiskChecks checks={buyProposal.risk_checks} />
                </div>
              )}
              {buyError && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{buyError}</p>}

              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={!validBuy || buyBusy || buyProposal?.risk_passed === false}
                  className="rounded-lg bg-[#1D4ED8] px-4 py-2 text-sm font-medium text-white hover:bg-[#1E40AF] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {buyBusy ? '风控检查与确认中…' : '确认模拟买入'}
                </button>
              </div>
            </form>
          </dialog>

          {/* Stock Title + Key Deterministic Metrics */}
          <div className="rounded-xl border border-zinc-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.03)]">
            {embedded ? <h2 className="text-sm font-semibold text-zinc-900">技术指标与估值</h2> : <div className="flex flex-wrap items-baseline justify-between gap-4 border-b border-zinc-100 pb-4">
              <div className="flex items-baseline gap-3">
                <h1 className="text-2xl font-semibold tracking-tight text-zinc-900">{overview.name}</h1>
                <span className="font-num text-sm text-zinc-400">{overview.symbol}</span>
                <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-zinc-600">
                  {ind.trend || '区间整理'}
                </span>
              </div>
              <div className="flex items-baseline gap-3">
                <span className={`font-num text-2xl font-semibold ${pctClass(changePct)}`}>
                  {latestPrice > 0 ? `¥${latestPrice.toFixed(2)}` : '--'}
                </span>
                <span className={`font-num text-sm font-semibold ${pctClass(changePct)}`}>
                  {fmtPct(changePct)}
                </span>
              </div>
            </div>}

            <div className={`mt-4 grid grid-cols-2 gap-4 ${embedded ? '' : 'sm:grid-cols-4 lg:grid-cols-8'}`}>
              {[
                { label: 'MACD', val: ind.macd_signal || '--' },
                { label: 'RSI(14)', val: ind.rsi14 ?? '--' },
                { label: '5日量比', val: ind.vol_ratio5 ?? '--' },
                { label: '换手率', val: ind.turnover !== undefined ? `${ind.turnover}%` : '--' },
                { label: '动态 PE', val: overview.spot?.pe_ttm ?? '--' },
                { label: '市净率 PB', val: overview.spot?.pb ?? '--' },
                { label: '20日支撑', val: typeof ind.support_20d === 'number' ? `¥${ind.support_20d.toFixed(2)}` : '--' },
                { label: '20日压力', val: typeof ind.resistance_20d === 'number' ? `¥${ind.resistance_20d.toFixed(2)}` : '--' },
              ].map((m) => (
                <div key={m.label}>
                  <div className="text-xs text-zinc-400">{m.label}</div>
                  <div className="font-num mt-1 text-sm font-semibold text-zinc-900">{m.val}</div>
                </div>
              ))}
            </div>
          </div>

          {/* Main Asymmetric Grid: Chart (7) + News (5) */}
          <div className={`grid grid-cols-1 gap-6 ${embedded ? '' : 'lg:grid-cols-12'}`}>
            {!embedded && <div className="min-w-0 rounded-xl border border-zinc-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.03)] lg:col-span-8">
              <KlineChart data={overview.kline} height={360} />
            </div>}

            <div className={`min-w-0 rounded-xl border border-zinc-200 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.03)] ${embedded ? '' : 'lg:col-span-4'}`}>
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
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded-md bg-slate-100 px-2.5 py-1 font-num text-xs text-zinc-600">
                    模型：{latestReport.model_used}
                  </span>
                  {reportDate && !Number.isNaN(reportDate.getTime()) && (
                    <time dateTime={reportDate.toISOString()} className="font-num whitespace-nowrap text-xs text-zinc-500">
                      {reportDate.toLocaleString('zh-CN', { hour12: false })}
                    </time>
                  )}
                  <span
                    className={`font-num rounded-md border px-2.5 py-1 text-xs font-semibold ${ratingMeta(latestReport.rating).cls}`}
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
                  <p className="mt-1.5 whitespace-pre-line text-sm leading-relaxed text-zinc-800">{latestReport.final_verdict}</p>
                  <div className="font-num mt-3 flex flex-wrap gap-5 border-t border-blue-100 pt-2.5 text-xs text-zinc-600">
                    <span>
                      建议方向：<strong className="text-zinc-900">{actionLabels[latestReport.suggested_action] ?? '暂无建议'}</strong>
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
                    <p className="mt-2 whitespace-pre-line text-xs leading-relaxed text-zinc-600">{latestReport.technical_summary}</p>
                  </div>
                  <div className="rounded-xl border border-zinc-200 bg-slate-50/50 p-4">
                    <div className="text-xs font-semibold text-zinc-700">基本面分析师</div>
                    <p className="mt-2 whitespace-pre-line text-xs leading-relaxed text-zinc-600">{latestReport.fundamental_summary}</p>
                  </div>
                  <div className="rounded-xl border border-zinc-200 bg-slate-50/50 p-4">
                    <div className="text-xs font-semibold text-zinc-700">资金与舆情分析师</div>
                    <p className="mt-2 whitespace-pre-line text-xs leading-relaxed text-zinc-600">{latestReport.sentiment_summary}</p>
                  </div>
                </div>

                {/* Bull vs Bear Debate (A-Share Red Bull vs Green Bear) */}
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  <div className="rounded-xl border border-red-200/80 bg-red-50/30 p-4">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-red-700">
                      <TrendingUp className="h-4 w-4" />
                      多头研究员核心论据
                    </div>
                    <ul className="mt-2 list-disc space-y-1 pl-4 text-xs leading-relaxed text-zinc-700">
                      {parseThesisItems(latestReport.bull_thesis).map((item, index) => <li key={index}>{item}</li>)}
                    </ul>
                  </div>
                  <div className="rounded-xl border border-emerald-200/80 bg-emerald-50/30 p-4">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-emerald-700">
                      <TrendingDown className="h-4 w-4" />
                      空头风控研究员核心论据
                    </div>
                    <ul className="mt-2 list-disc space-y-1 pl-4 text-xs leading-relaxed text-zinc-700">
                      {parseThesisItems(latestReport.bear_thesis).map((item, index) => <li key={index}>{item}</li>)}
                    </ul>
                  </div>
                </div>

                {/* Risk Warnings */}
                <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50/50 px-3.5 py-2.5 text-xs text-amber-900">
                  <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                  <span className="whitespace-pre-line">{latestReport.risk_warnings}</span>
                </div>
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  )
}
