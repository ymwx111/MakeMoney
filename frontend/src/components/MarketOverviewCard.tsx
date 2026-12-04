import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, RefreshCw, X } from 'lucide-react'
import { api, fmtPct, pctClass, type IndexIntradayResponse, type MarketOverviewIndex, type MarketOverviewResponse } from '../api/client'
import { marketClock, useTradingPoll } from './QuickPriceChart'
import { ResearchChart } from './ResearchChart'

export interface MarketOverviewCardProps {
  enabled: boolean
  busy?: boolean
  onAskMarket?: (prompt: string) => void
}

const coreIndices = [
  { code: 'sh000001', symbol: '000001', name: '上证指数' },
  { code: 'sz399001', symbol: '399001', name: '深证成指' },
  { code: 'sz399006', symbol: '399006', name: '创业板指' },
  { code: 'sh000688', symbol: '000688', name: '科创50' },
] as const
const pointFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const deltaFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero' })
const shanghaiTime = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
type Span = IndexIntradayResponse['span']

function fmtTurnover(yuan: number | null | undefined) {
  if (yuan == null || !Number.isFinite(yuan) || yuan <= 0) return '—'
  if (yuan >= 1e12) return `${(yuan / 1e12).toFixed(2)} 万亿`
  if (yuan >= 1e8) return `${(yuan / 1e8).toLocaleString('zh-CN', { maximumFractionDigits: yuan >= 1e11 ? 0 : 1 })} 亿`
  return `${Math.round(yuan / 1e4).toLocaleString('zh-CN')} 万`
}

function marketPhaseKey() {
  const { date, minute, weekday } = marketClock()
  // Refresh the server's session label at phase changes even when trading polls are paused.
  const phase = weekday ? [555, 570, 691, 780, 901].filter(boundary => minute >= boundary).length : 0
  return `${date}-${phase}`
}

function indexPoints(series: IndexIntradayResponse, tick: MarketOverviewIndex | undefined, date: string) {
  const { points } = series
  const last = points[points.length - 1]
  if (!last || !tick?.is_trading_time || tick.date !== date || !tick.as_of || (series.quote && tick.as_of < series.quote.as_of)) return points
  const time = tick.as_of.slice(11, 16)
  if (!/^\d{2}:\d{2}$/.test(time) || time < '09:30' || time > '15:00') return points
  // ResearchChart uses UTC timestamps carrying the Shanghai wall-clock time.
  const timestamp = Date.parse(`${date}T${time}:00Z`) / 1000
  if (!Number.isFinite(timestamp) || timestamp < last.timestamp) return points

  const replaced = last?.timestamp === timestamp ? last : undefined
  let history = replaced ? points.slice(0, -1) : points
  if (last.date !== date) {
    const previousDates = [...new Set(points.map(point => point.date))].slice(-4)
    history = series.span === '1d' ? [] : points.filter(point => previousDates.includes(point.date))
  }
  const today = history.filter(point => point.date === date)
  const previousLots = today.reduce((sum, point) => sum + point.volume, 0)
  const volume = tick.volume != null && Number.isFinite(tick.volume)
    ? Math.max(replaced?.volume ?? 0, tick.volume / 100 - previousLots)
    : replaced?.volume ?? 0
  const avgPrice = today.reduce((sum, point) => sum + point.price, tick.price) / (today.length + 1)
  return [...history, { timestamp, date, time, price: tick.price, volume, avg_price: avgPrice, change_pct: tick.change_pct }]
}

function IndexChartPlot({ code, name, span, tick, date, enabled }: {
  code: string; name: string; span: Span; tick?: MarketOverviewIndex; date: string; enabled: boolean
}) {
  const [series, setSeries] = useState<IndexIntradayResponse>()
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const loadIntraday = useCallback(async (signal: AbortSignal) => {
    try {
      const next = await api.getIndexIntraday(code, span, signal)
      if (signal.aborted) return
      setSeries(current => {
        const nextLast = next.points[next.points.length - 1]
        const currentLast = current?.points[current.points.length - 1]
        if (current && (!nextLast || (currentLast && nextLast.timestamp < currentLast.timestamp)
          || (next.quote && current.quote && next.quote.as_of < current.quote.as_of))) return current
        return next
      })
      setFailed(false)
    } catch {
      if (!signal.aborted) setFailed(true)
    }
  }, [code, span])
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    setFailed(false)
    void loadIntraday(controller.signal)
    return () => controller.abort()
  }, [enabled, loadIntraday, date, attempt])
  useTradingPoll(enabled, 20_000, loadIntraday, false)

  const points = useMemo(() => series ? indexPoints(series, tick, date) : [], [series, tick, date])
  if (!points.length) return <div className="market-chart-message today-note" role="status">
    {failed ? '指数走势载入失败。' : series ? '所选区间暂无分时数据。' : '正在读取指数走势…'}
    {(failed || series) && <button type="button" className="research-board-link" onClick={() => {
      setSeries(undefined)
      setAttempt(value => value + 1)
    }}>重试</button>}
  </div>

  const lastDate = points[points.length - 1].date
  const quote = tick?.as_of && (!series?.quote || tick.as_of >= series.quote.as_of) ? tick : series?.quote
  const baseline = quote?.date === lastDate && quote?.prev_close != null && quote.prev_close > 0
    ? quote.prev_close : points[points.findIndex(point => point.date === lastDate) - 1]?.price
  const intradayVolume = points.map((point, index) => ({ close: point.price, volume: point.volume,
    open: points[index - 1]?.date === point.date ? points[index - 1].price
      : point.change_pct != null && point.change_pct > -100 ? point.price / (1 + point.change_pct / 100) : point.price }))
  return <div className="market-chart-body">
    <ResearchChart key={`${code}-${span}`} dates={points.map(point => point.date)} timestamps={points.map(point => point.timestamp)}
      intradaySpan={span} lines={[
        { label: '点位', color: '#1D4ED8', values: points.map(point => point.price) },
        { label: '均线', color: '#D97706', values: points.map(point => point.avg_price) },
      ]} candles={intradayVolume} showCandles={false} showVolume preserveViewport baselinePrice={baseline} height={176}
      label={`${name}${span === '5d' ? '近5日' : '分时'}走势`} />
  </div>
}

function MarketIndexChart({ index, tick, date, enabled, busy, onAskMarket, onClose }: MarketOverviewCardProps & {
  index: typeof coreIndices[number]; tick?: MarketOverviewIndex; date: string; onClose: () => void
}) {
  const [span, setSpan] = useState<Span>('1d')
  const { code, symbol } = index
  const name = tick?.name ?? index.name
  return <div className="market-index-chart">
    <header className="market-chart-header">
      <strong>{name} <span className="font-num">· {symbol}</span></strong>
      <div className="market-card-actions">
        <div className="quick-periods" role="group" aria-label="指数走势周期">
          <button type="button" aria-pressed={span === '1d'} onClick={() => setSpan('1d')}>分时</button>
          <button type="button" className="font-num" aria-pressed={span === '5d'} onClick={() => setSpan('5d')}>5日</button>
        </div>
        {onAskMarket && <button type="button" className="research-board-link" disabled={busy}
          onClick={() => onAskMarket(`分析${name}（${symbol}）${span === '5d' ? '近5日' : '今日分时'}走势和关键支撑压力。`)}>问走势</button>}
        <button type="button" className="research-icon" aria-label="收起指数走势" onClick={onClose}><X size={16} aria-hidden="true" /></button>
      </div>
    </header>
    <IndexChartPlot key={span} code={code} name={name} span={span} tick={tick} date={date} enabled={enabled} />
  </div>
}

export function MarketOverviewCard({ enabled, busy, onAskMarket }: MarketOverviewCardProps) {
  const [overview, setOverview] = useState<MarketOverviewResponse>()
  const [selectedCode, setSelectedCode] = useState<string>()
  const [refreshing, setRefreshing] = useState(false)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [phase, setPhase] = useState(marketPhaseKey)
  const requests = useRef({ issued: 0, quotes: 0, radar: 0 })
  const date = marketClock().date

  const load = useCallback(async (includeRadar: boolean, signal: AbortSignal) => {
    const request = ++requests.current.issued
    const next = await api.getMarketOverview(includeRadar, signal)
    if (signal.aborted) return
    const updateQuotes = request > requests.current.quotes
    const updateRadar = includeRadar && request > requests.current.radar
    if (updateQuotes) requests.current.quotes = request
    if (updateRadar) requests.current.radar = request
    setOverview(current => {
      const quotes = !current || updateQuotes ? next : current
      return { ...quotes, radar: updateRadar ? next.radar : current?.radar ?? null }
    })
    setFailed(false)
  }, [])
  const loadFull = useCallback((signal: AbortSignal) => load(true, signal), [load])
  const loadQuotes = useCallback((signal: AbortSignal) => load(false, signal), [load])
  const pollActive = useTradingPoll(enabled, 3_000, loadQuotes, false)
  useTradingPoll(enabled, 30_000, loadFull, false)

  useEffect(() => {
    if (!enabled) return
    const updatePhase = () => {
      if (document.visibilityState === 'visible') setPhase(marketPhaseKey())
    }
    const timer = window.setInterval(updatePhase, 3_000)
    document.addEventListener('visibilitychange', updatePhase)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', updatePhase)
    }
  }, [enabled])
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    setRefreshing(true)
    setFailed(false)
    void loadFull(controller.signal).catch(() => {
      if (!controller.signal.aborted) setFailed(true)
    }).finally(() => {
      if (!controller.signal.aborted) setRefreshing(false)
    })
    return () => controller.abort()
  }, [attempt, enabled, loadFull, phase])

  const refresh = () => setAttempt(value => value + 1)
  const { indices = [], radar, session, as_of: asOf, source } = overview ?? {}
  const selected = coreIndices.find(index => index.code === selectedCode)
  const liveSyncActive = pollActive && indices.some(index => index.is_trading_time && index.date === date)
  const breadth = radar ? radar.advancing + radar.flat + radar.declining : 0
  const leaders = (radar?.top_sectors ?? []).filter(sector => sector.name !== '行情暂不可用').slice(0, 3)
  const leaderNames = new Set(leaders.map(sector => sector.name))
  const laggards = (radar?.bottom_sectors ?? []).filter(sector => sector.name !== '行情暂不可用' && !leaderNames.has(sector.name)).slice(0, 3)
  const sectors = [{ label: '领涨', movers: leaders }, { label: '领跌', movers: laggards }]

  return <section className="today-card market-overview-card" aria-labelledby="market-overview-title">
    <header className="market-card-header">
      <div className="today-card-heading">
        <h3 id="market-overview-title">A 股大盘</h3>
        {session && <span className="today-session">{session.label}{liveSyncActive && session.status === 'TRADING' && <> · <span className="font-num">3</span>秒同步</>}</span>}
      </div>
      <div className="market-card-actions">
        <button type="button" className="research-icon market-refresh" aria-label="刷新大盘" title="刷新大盘"
          aria-busy={enabled && refreshing} disabled={!enabled || refreshing} onClick={refresh}>
          <RefreshCw size={16} aria-hidden="true" />
        </button>
        {onAskMarket && <button type="button" className="research-board-link" disabled={busy}
          onClick={() => onAskMarket('帮我复盘今天 A 股大盘主要指数走势、两市成交量能、领涨领跌板块和市场情绪。')}>问大盘</button>}
      </div>
    </header>
    <div className="market-indices-grid">
      {coreIndices.map(index => {
        const tick = indices.find(item => item.code === index.code)
        const pressed = selectedCode === index.code
        const tone = pctClass(tick?.change_pct)
        return <button key={index.code} type="button" className="market-index-tile" aria-pressed={pressed}
          onClick={() => setSelectedCode(pressed ? undefined : index.code)}>
          <span className="market-index-heading"><strong>{tick?.name ?? index.name}</strong>
            <small>{pressed ? '收起' : '分时'}<ChevronDown size={12} aria-hidden="true" /></small>
          </span>
          <span className={`market-index-price font-num ${tone}`}>{tick ? pointFormat.format(tick.price) : '—'}</span>
          <span className={`market-index-change font-num ${tone}`}>
            <span>{tick?.change_pct == null ? '—' : fmtPct(tick.change_pct)}</span>
            <span>{tick?.change == null ? '—' : deltaFormat.format(tick.change)}</span>
          </span>
        </button>
      })}
    </div>
    {selected && <MarketIndexChart key={selected.code} index={selected} tick={indices.find(item => item.code === selectedCode)}
      date={date} enabled={enabled} busy={busy} onAskMarket={onAskMarket} onClose={() => setSelectedCode(undefined)} />}
    {indices.length === 0 && enabled && <div className="today-note market-status" role="status">
      {refreshing || (!failed && !overview) ? '正在读取大盘行情…' : <>大盘指数行情暂不可用。<button type="button" className="research-board-link" onClick={refresh}>重试</button></>}
    </div>}
    <div className="market-pulse-strip">
      <div className="market-pulse-meta">
        <span className="market-turnover">两市成交额 <strong className="font-num">{fmtTurnover(overview?.total_turnover_yuan)}</strong></span>
        {radar && <div className="market-pulse-tags">
          <span>情绪 <strong className="font-num">{radar.sentiment_score}</strong> · {radar.sentiment_label}</span>
          <span>{radar.source === 'akshare' ? '全市场' : <>核心<span className="font-num">30</span>龙头样本</>}</span>
        </div>}
      </div>
      {radar && breadth > 0 && <>
        <div className="market-breadth-bar" aria-hidden="true">
          <span style={{ flexGrow: radar.advancing }} />
          <span style={{ flexGrow: radar.flat }} />
          <span style={{ flexGrow: radar.declining }} />
        </div>
        <div className="market-breadth-counts font-num">
          <span><span className="ashare-up">涨 {radar.advancing}</span> · <span className="ashare-flat">平 {radar.flat}</span> · <span className="ashare-down">跌 {radar.declining}</span></span>
          {(radar.source === 'akshare' || radar.limit_up > 0 || radar.limit_down > 0) && <span>涨停 {radar.limit_up} · 跌停 {radar.limit_down}</span>}
        </div>
      </>}
    </div>
    {(leaders.length > 0 || laggards.length > 0) && <div className="market-sectors">
      {sectors.filter(group => group.movers.length).map(({ label, movers }) => <div key={label} className="market-sector-group">
        <span>{label}</span>
        <div>{movers.map(sector => <button key={sector.name} type="button" className="market-sector-pill" disabled={busy || !onAskMarket}
          onClick={() => onAskMarket?.(`分析今天「${sector.name}」板块的涨跌驱动逻辑和主要龙头表现。`)}>
          {sector.name} <span className={`font-num ${pctClass(sector.change_pct)}`}>{fmtPct(sector.change_pct)}</span>
        </button>)}</div>
      </div>)}
    </div>}
    {(asOf || source) && <footer className="market-source">
      {asOf && <>截至 <time className="font-num" dateTime={asOf}>{shanghaiTime.format(new Date(asOf))}</time>（北京时间）</>}
      {asOf && source && ' · '}{source}
    </footer>}
  </section>
}
