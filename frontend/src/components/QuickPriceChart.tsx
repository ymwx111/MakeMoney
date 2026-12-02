import { useEffect, useMemo, useState } from 'react'
import { ArrowUpRight, CandlestickChart, LineChart } from 'lucide-react'
import { api, type QuickStockChart } from '../api/client'
import { ResearchChart } from './ResearchChart'

export interface PriceRange { start_date: string; end_date: string }
const adjustments: Record<string, string> = { qfq: '前复权', hfq: '后复权', none: '不复权', raw: '不复权' }

export function QuickPriceChart({ symbol, days, onDays, line, onLine, onRange, onAsk, busy }: {
  symbol: string
  days: number
  onDays: (days: number) => void
  line: boolean
  onLine: (line: boolean) => void
  onRange: (range?: PriceRange) => void
  onAsk: (prompt: string) => void
  busy: boolean
}) {
  const [result, setResult] = useState<QuickStockChart>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [date, setDate] = useState<string>()
  useEffect(() => {
    const controller = new AbortController()
    setResult(undefined)
    setError('')
    setDate(undefined)
    api.getQuickStockChart(symbol, days, controller.signal).then(response => {
      if (!controller.signal.aborted) setResult(response)
    }).catch(error => { if (!controller.signal.aborted) setError(error instanceof Error ? error.message : '行情读取失败') })
    return () => controller.abort()
  }, [symbol, days, attempt])

  const bars = result?.bars
  const lastDate = result?.metadata.actual_end ?? bars?.[bars.length - 1]?.date
  const notes = result?.missing.filter(note => !(result.metadata.stale && lastDate && note.startsWith(`可用日线截至 ${lastDate}`)))
  const dates = useMemo(() => (bars ?? []).map(row => row.date), [bars])
  const lines = useMemo(() => {
    if (!bars?.length) return []
    return [
      ...(line ? [{ label: '收盘价', color: '#185e49', values: bars.map(row => row.close) }] : []),
      { label: 'MA5', color: '#b07421', values: bars.map(row => row.ma5 ?? null) },
      { label: 'MA20', color: '#68599c', values: bars.map(row => row.ma20 ?? null) },
    ].filter(series => series.values.some(value => value != null))
  }, [line, bars])
  useEffect(() => {
    onRange(date ? { start_date: date, end_date: date } : dates.length ?
      { start_date: dates[0], end_date: dates[dates.length - 1] } : undefined)
  }, [date, dates, onRange])

  return <section className="quick-price-chart research-block" aria-label="个股历史行情">
    <header><h3><CandlestickChart size={16} />日线走势</h3>
      <button type="button" className="research-secondary" onClick={() => onLine(!line)}>
        {line ? <CandlestickChart size={14} /> : <LineChart size={14} />}{line ? '看 K 线' : '看折线'}
      </button>
    </header>
    <div className="quick-periods" role="group" aria-label="走势交易日数">
      {[20, 60, 120, 250].map(value => <button type="button" key={value} aria-pressed={value === days} onClick={() => onDays(value)}>{value} 日</button>)}
    </div>
    {bars?.length ? <>
      <ResearchChart dates={dates} lines={lines} candles={bars} showCandles={!line} showVolume label={line ? '收盘价折线及成交量' : '日 K 线及成交量'} height={221}
        selection={date ? { date } : undefined} onPick={setDate} />
      <p className="quick-chart-source">{result?.metadata.source} · {dates[0]} 至 {dates[dates.length - 1]} · {result && (adjustments[result.metadata.adjustment] ?? result.metadata.adjustment)}{result?.metadata.volume_unit && ` · 成交量（${result.metadata.volume_unit}）`}</p>
      {result?.metadata.stale && <p className="quick-chart-source">最近可用日线截至 {lastDate}</p>}
      {!!notes?.length && <p className="quick-chart-source">{notes.join(' · ')}</p>}
      <div className="quick-chart-ask">
        {date && <button type="button" className="research-secondary" onClick={() => setDate(undefined)}>清除选日</button>}
        <button type="button" className="research-secondary" disabled={busy} onClick={() => onAsk(date ? `分析 ${symbol} 在 ${date} 的量价表现。` : `分析 ${symbol} 在 ${dates[0]} 到 ${dates[dates.length - 1]} 的走势。`)}>
          {date ? `问 ${date}` : '问这段走势'}<ArrowUpRight size={14} />
        </button>
      </div>
    </> : result || error ? <div className="quick-chart-message"><p role="status">{error || result?.missing.join(' · ') || '所选区间暂无日线数据。'}</p>
      <button type="button" className="research-secondary" onClick={() => setAttempt(value => value + 1)}>重新获取走势</button></div> :
      <p className="quick-chart-message" role="status">正在读取最近 {days} 个交易日的行情…</p>}
  </section>
}
