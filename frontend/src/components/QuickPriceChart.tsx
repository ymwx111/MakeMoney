import { useCallback, useEffect, useMemo, useState } from 'react'
import { ArrowUpRight, CandlestickChart, LineChart } from 'lucide-react'
import { api, fmtPct, type IntradayChartResponse, type IntradayPoint, type LiveQuoteTick, type QuickStockChart } from '../api/client'
import { numberValue, ResearchChart, type PriceReferenceLine } from './ResearchChart'

export interface PriceRange { start_date: string; end_date: string }
export interface ChartHolding {
  quantity?: number | null
  avg_cost?: string | number | null
  stop_loss_price?: string | number | null
  take_profit_price?: string | number | null
  current_price?: number | null
}

const adjustments: Record<string, string> = { qfq: '前复权', hfq: '后复权', none: '不复权', raw: '不复权' }
const referencePrices = [
  { field: 'avg_cost', label: '成本价', color: '#1D4ED8' },
  { field: 'stop_loss_price', label: '计划止损', color: '#059669' },
  { field: 'take_profit_price', label: '计划止盈', color: '#DC2626' },
] as const
const holdingPrice = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 4 })
const holdingQuantity = new Intl.NumberFormat('zh-CN')
const periods = [['1d', '分时'], ['5d', '5日'], [20, '20日'], [60, '60日'], [120, '120日'], [250, '250日']] as const
export type ChartPeriod = typeof periods[number][0]

function lastItem<T>(values?: readonly T[]): T | undefined {
  return values?.[values.length - 1]
}

export function marketClock(now = Date.now()) {
  const shanghai = new Date(now + 8 * 60 * 60 * 1000)
  const minute = shanghai.getUTCHours() * 60 + shanghai.getUTCMinutes()
  const weekday = shanghai.getUTCDay() >= 1 && shanghai.getUTCDay() <= 5
  return { date: shanghai.toISOString().slice(0, 10), minute, weekday,
    trading: weekday && ((minute >= 570 && minute < 690) || (minute >= 780 && minute < 900)) }
}

export function defaultChartPeriod(): ChartPeriod {
  return marketClock().trading ? '1d' : 60
}

export function useTradingPoll(enabled: boolean, interval: number, poll: (signal: AbortSignal) => Promise<void>, immediate = true) {
  const [active, setActive] = useState(false)
  useEffect(() => {
    let pending: AbortController | undefined
    function run(fetch = true) {
      const canPoll = enabled && document.visibilityState === 'visible' && marketClock().trading
      setActive(canPoll)
      if (!canPoll) {
        pending?.abort()
        pending = undefined
        return
      }
      if (!fetch || pending) return
      const request = new AbortController()
      pending = request
      void poll(request.signal).catch(() => undefined).finally(() => {
        if (pending === request) pending = undefined
      })
    }
    run(immediate)
    if (!enabled) return
    const pollIfVisible = () => run()
    const timer = window.setInterval(pollIfVisible, interval)
    document.addEventListener('visibilitychange', pollIfVisible)
    return () => {
      pending?.abort()
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', pollIfVisible)
    }
  }, [enabled, interval, poll, immediate])
  return active
}

export function holdingReferenceLines(holding?: ChartHolding): PriceReferenceLine[] {
  return referencePrices.flatMap(({ field, label, color }) => {
    const price = numberValue(holding?.[field])
    return price != null && (field === 'avg_cost' || price > 0) ? [{ price, label, color }] : []
  })
}

function patchIntraday(series: IntradayChartResponse, tick: LiveQuoteTick): IntradayPoint[] {
  const { points } = series
  const last = lastItem(points)
  if (last && tick.date < last.date) return points
  const time = tick.as_of.slice(11, 16)
  if (time < '09:30' || time > '15:00') return points
  const timestamp = Math.max(last?.timestamp ?? 0, Date.parse(`${tick.date}T${time}:00Z`) / 1000)
  const replaced = last?.timestamp === timestamp ? last : undefined
  let before = replaced ? points.slice(0, -1) : points
  if (last && last.date !== tick.date) {
    const days = [...new Set(points.map(point => point.date))]
    before = series.span === '1d' ? [] : points.filter(point => point.date >= (days.slice(-4)[0] ?? tick.date))
  }
  const lots = tick.volume == null ? null : tick.volume / 100
  const previous = before.reduce((sum, point) => sum + (point.date === tick.date ? point.volume : 0), 0)
  const volume = lots == null ? replaced?.volume ?? 0 : Math.max(0, lots - previous)
  const averages = lots && tick.amount != null ? [tick.amount / (lots * 100), tick.amount / lots] : []
  const avg = averages.find(value => value >= tick.price * 0.5 && value <= tick.price * 2)
  return [...before, { timestamp, date: tick.date, time: replaced?.time ?? time, price: tick.price,
    avg_price: avg ?? (last?.date === tick.date ? last.avg_price : tick.price), volume, change_pct: tick.change_pct }]
}

function patchDaily(result: QuickStockChart, tick: LiveQuoteTick): QuickStockChart {
  const { metadata, bars } = result
  const last = lastItem(bars)
  const { open, high, low } = tick
  if (!last || !metadata.actual_end || tick.date <= metadata.actual_end || tick.date < last.date
    || tick.as_of.slice(11, 16) < '09:30' || open == null || high == null || low == null
    || Math.min(open, high, low) <= 0) return result
  const previous = last.is_intraday && last.date === tick.date ? last : undefined
  const history = last.is_intraday ? bars.slice(0, -1) : bars
  const average = (window: number, previousAverage?: number | null) => {
    if (previous && previousAverage != null) return previousAverage + (tick.price - previous.close) / window
    if (history.length < window - 1) return null
    return (history.slice(1 - window).reduce((sum, bar) => sum + bar.close, 0) + tick.price) / window
  }
  const volume = tick.volume == null ? previous?.volume ?? null : tick.volume / (metadata.volume_unit === '手' ? 100 : 1)
  const bar = { date: tick.date, open, high, low, close: tick.price, volume,
    ma5: average(5, previous?.ma5), ma20: average(20, previous?.ma20), ma60: average(60, previous?.ma60), is_intraday: true }
  return { ...result, bars: [...history, bar], quote: tick,
    metadata: { ...metadata, has_intraday_bar: true, intraday_as_of: tick.as_of, intraday_source: tick.source },
    missing: result.missing.filter(note => !note.includes('未收盘或未来日期无可用数据')) }
}

export function QuickPriceChart({ symbol, period, onPeriod, line, onLine, onRange, onAsk, busy, holding,
  enabled = true, batched = false, liveTick, onLiveQuote, height = 221 }: {
  symbol: string
  period: ChartPeriod
  onPeriod: (period: ChartPeriod) => void
  line: boolean
  onLine: (line: boolean) => void
  onRange: (range?: PriceRange) => void
  onAsk: (prompt: string) => void
  busy: boolean
  holding?: ChartHolding
  height?: number
  enabled?: boolean
  batched?: boolean
  liveTick?: LiveQuoteTick
  onLiveQuote?: (tick: LiveQuoteTick) => void
}) {
  const [result, setResult] = useState<{ period: ChartPeriod; data: QuickStockChart | IntradayChartResponse }>()
  const [localTick, setLocalTick] = useState<LiveQuoteTick>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [date, setDate] = useState<string>()
  const [showAllReferences, setShowAllReferences] = useState(false)
  const clock = marketClock()
  const intraday = typeof period === 'string' ? period : undefined
  const load = useCallback(async (signal: AbortSignal) => {
    const data = typeof period === 'string'
      ? await api.getStockIntraday(symbol, period, signal)
      : await api.getQuickStockChart(symbol, period, signal)
    if (!signal.aborted) setResult(current => {
      // A failed reconciliation can return an empty payload. Keep the last usable view.
      if ('points' in data && current?.period === period && 'points' in current.data) {
        if (!data.points.length || (lastItem(data.points)?.timestamp ?? 0) < (lastItem(current.data.points)?.timestamp ?? 0)
          || (data.quote && current.data.quote && data.quote.as_of < current.data.quote.as_of)) return current
      }
      return { period, data }
    })
  }, [symbol, period])
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    setError('')
    setDate(undefined)
    setShowAllReferences(false)
    void load(controller.signal).catch(error => { if (!controller.signal.aborted) setError(error instanceof Error ? error.message : '行情读取失败') })
    return () => controller.abort()
  }, [load, attempt, enabled, clock.date])
  const fetchTick = useCallback(async (signal: AbortSignal) => {
    const { quotes } = await api.getLiveQuotes([symbol], signal)
    const tick = quotes[symbol]
    if (!signal.aborted && tick?.is_trading_time && tick.date === marketClock().date) {
      setLocalTick(current => !current || tick.as_of >= current.as_of ? tick : current)
    }
  }, [symbol])
  const active = useTradingPoll(enabled && !batched, 3_000, fetchTick)
  useTradingPoll(enabled && Boolean(intraday), 20_000, load, false)

  const data = result?.period === period && result.data.symbol === symbol ? result.data : undefined
  const daily = data && 'bars' in data ? data : undefined
  const series = data && 'points' in data ? data : undefined
  const candidate = liveTick && (!localTick || liveTick.as_of >= localTick.as_of) ? liveTick : localTick
  const tick = candidate?.symbol === symbol && candidate.date === clock.date ? candidate : undefined
  const chart = useMemo(() => daily && (tick && (!daily.quote || tick.as_of >= daily.quote.as_of) ? patchDaily(daily, tick) : daily), [daily, tick])
  const points = useMemo(() => series && (tick && (!series.quote || tick.as_of >= series.quote.as_of)
    ? patchIntraday(series, tick) : series.points), [series, tick])
  const quote = intraday ? (tick && (!series?.quote || tick.as_of >= series.quote.as_of) ? tick : series?.quote) : chart?.quote ?? tick
  useEffect(() => { if (enabled && quote) onLiveQuote?.(quote) }, [enabled, quote, onLiveQuote])

  const bars = chart?.bars
  const { avg_cost, stop_loss_price, take_profit_price } = holding ?? {}
  const referenceLines = useMemo(() => holdingReferenceLines({ avg_cost, stop_loss_price, take_profit_price }), [avg_cost, stop_loss_price, take_profit_price])
  const cost = referenceLines.find(item => item.label === '成本价')?.price
  const stop = referenceLines.find(item => item.label === '计划止损')?.price
  const current = quote?.price ?? holding?.current_price ?? lastItem(points)?.price ?? lastItem(bars)?.close
  const distance = stop != null && current != null && current > 0 ? (current - stop) / current * 100 : null
  const lastDate = chart?.metadata.actual_end
  const notes = chart?.missing.filter(note => !(chart.metadata.stale && lastDate && note.startsWith(`可用日线截至 ${lastDate}`)))
  const dates = useMemo(() => (points ?? bars ?? []).map(row => row.date), [points, bars])
  const timestamps = useMemo(() => points?.map(row => row.timestamp), [points])
  const intradayVolume = useMemo(() => points?.map((row, index) => ({ close: row.price, volume: row.volume,
    open: points[index - 1]?.date === row.date ? points[index - 1].price
      : row.change_pct != null ? row.price / (1 + row.change_pct / 100) : row.price })), [points])
  const lastPointDate = lastItem(points)?.date
  const baseline = quote?.prev_close && quote.prev_close > 0 && quote.date === lastPointDate
    ? quote.prev_close : lastItem(points?.filter(point => point.date !== lastPointDate))?.price
  const nearby = useMemo(() => {
    if (!points?.length) return referenceLines
    const prices = points.map(row => row.price)
    return referenceLines.filter(({ price }) => price >= Math.min(...prices) * 0.92 && price <= Math.max(...prices) * 1.08)
  }, [points, referenceLines])
  const lines = useMemo(() => {
    if (points?.length) return [
      { label: '现价', color: '#1D4ED8', values: points.map(row => row.price) },
      { label: '均价', color: '#D97706', values: points.map(row => row.avg_price) },
    ]
    if (!bars?.length) return []
    return [
      ...(line ? [{ label: '收盘价', color: '#1D4ED8', values: bars.map(row => row.close) }] : []),
      { label: 'MA5', color: '#b07421', values: bars.map(row => row.ma5 ?? null) },
      { label: 'MA20', color: '#68599c', values: bars.map(row => row.ma20 ?? null) },
    ].filter(series => series.values.some(value => value != null))
  }, [line, bars, points])
  const rangeStart = dates[0]
  const rangeEnd = lastItem(dates)
  useEffect(() => {
    onRange(intraday ? undefined : date ? { start_date: date, end_date: date } : rangeStart && lastDate ?
      { start_date: rangeStart, end_date: lastDate } : undefined)
  }, [intraday, date, rangeStart, lastDate, onRange])
  const synced = (batched ? clock.trading && document.visibilityState === 'visible' : active) && quote?.is_trading_time && quote.date === clock.date
  const closed = !clock.weekday || clock.minute >= 900 || (rangeEnd && rangeEnd < clock.date && clock.minute < 570)
  const statusTime = quote?.as_of.slice(11, synced ? 19 : 16) ?? lastItem(points)?.time ?? (closed && lastDate ? '15:00' : undefined)
  const status = synced ? '3秒实时同步' : closed ? '已收盘' : clock.minute >= 690 && clock.minute < 780 ? '午间休市' : ''

  return <section className="quick-price-chart research-block min-w-0" aria-label="个股行情走势">
    <header className="flex flex-wrap">
      <h3>{intraday ? <LineChart size={16} /> : <CandlestickChart size={16} />}{intraday ? '分时走势' : '日线走势'}</h3>
      <div className="flex flex-wrap items-center gap-2">
        {status && statusTime && <span className="font-num rounded-full bg-slate-100 px-2.5 py-1 text-[13px] text-zinc-600">{status} · {statusTime}</span>}
        {!intraday && <button type="button" className="research-secondary" onClick={() => onLine(!line)}>
          {line ? <CandlestickChart size={14} /> : <LineChart size={14} />}{line ? '看 K 线' : '看折线'}
        </button>}
      </div>
    </header>
    {holding && <p className="font-num rounded-lg bg-slate-50 px-3 py-2 text-[13px] leading-[1.6] text-zinc-700">
      {holding.quantity == null ? '股数待补充' : `持有 ${holdingQuantity.format(holding.quantity)} 股`}
      {` · 成本 ${cost == null ? '—' : holdingPrice.format(cost)}`}
      {distance != null && ` · ${distance < 0 ? '低于止损' : '距止损'} ${fmtPct(Math.abs(distance), false)}${!quote && holding.current_price == null && !intraday ? '（按最近收盘）' : ''}`}
    </p>}
    <div className="quick-periods" role="group" aria-label="走势周期">
      {periods.map(([value, label]) => <button type="button" key={value} className="font-num" aria-pressed={value === period} onClick={() => {
        if (value === period) return
        setDate(undefined)
        onPeriod(value)
      }}>{label}</button>)}
    </div>
    {dates.length ? <>
      {intraday && nearby.length < referenceLines.length && <button className="research-secondary" type="button"
        aria-pressed={showAllReferences} onClick={() => setShowAllReferences(value => !value)}>叠加成本/止损线</button>}
      <ResearchChart key={period} dates={dates} timestamps={timestamps} intradaySpan={intraday} lines={lines}
        candles={intraday ? intradayVolume : bars} showCandles={!intraday && !line} showVolume preserveViewport
        label={intraday ? '分时现价、均价及成交量' : line ? '收盘价折线及成交量' : '日 K 线及成交量'} height={height}
        baselinePrice={intraday ? baseline : undefined} referenceLines={intraday && !showAllReferences ? nearby : referenceLines}
        selection={date && !intraday ? { date } : undefined} onPick={intraday ? undefined : picked => {
          if (lastDate && picked <= lastDate) setDate(picked)
        }} />
      <p className="quick-chart-source font-num">{series?.source ?? chart?.metadata.source} · {rangeStart}{rangeStart !== rangeEnd && ` 至 ${rangeEnd}`}
        {chart && ` · ${adjustments[chart.metadata.adjustment] ?? chart.metadata.adjustment}`}
        {(intraday || chart?.metadata.volume_unit) && ` · 成交量（${intraday ? '手' : chart?.metadata.volume_unit}）`}</p>
      {chart?.metadata.has_intraday_bar && <p className="quick-chart-source font-num">含今日盘中实时 K 线（未收盘 · {chart.metadata.intraday_source} {chart.metadata.intraday_as_of?.slice(11, 16)}），历史回测仍使用已收盘日线</p>}
      {chart?.metadata.stale && <p className="quick-chart-source font-num">最近可用日线截至 {lastDate}</p>}
      {!!notes?.length && <p className="quick-chart-source">{notes.join(' · ')}</p>}
      {!intraday && lastDate && <div className="quick-chart-ask">
        {date && <button type="button" className="research-secondary" onClick={() => setDate(undefined)}>清除选日</button>}
        <button type="button" className="research-secondary font-num" disabled={busy} onClick={() => onAsk(date ? `分析 ${symbol} 在 ${date} 的量价表现。` : `分析 ${symbol} 在 ${rangeStart} 到 ${lastDate} 的走势。`)}>
          {date ? `问 ${date}` : '问这段走势'}<ArrowUpRight size={14} />
        </button>
      </div>}
    </> : data || error ? <div className="quick-chart-message"><p role="status">{error || chart?.missing.join(' · ') || (intraday ? '所选区间暂无分时数据。' : '所选区间暂无日线数据。')}</p>
      <button type="button" className="research-secondary" onClick={() => setAttempt(value => value + 1)}>重新获取走势</button></div> :
      <p className="quick-chart-message" role="status">{intraday ? '正在读取分时行情…' : `正在读取最近 ${period} 个交易日的行情…`}</p>}
  </section>
}
