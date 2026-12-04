import { useEffect, useRef, useState } from 'react'
import { ColorType, CrosshairMode, createChart, type AutoscaleInfoProvider, type IChartApi, type ISeriesApi, type SeriesMarker, type Time, type UTCTimestamp } from 'lightweight-charts'
import type { ChartContext } from '../api/client'

export type ResearchRow = Record<string, unknown>
export type ResearchLine = { label: string; color: string; values: (number | null)[]; priceFormat?: 'price' | 'percent' }
export type ResearchMarker = { date: string; type: 'signal' | 'buy' | 'sell' }
export type PriceReferenceLine = { price: number; label: string; color: string }

export function asRecord(value: unknown): ResearchRow {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as ResearchRow : {}
}

export function asRows(value: unknown): ResearchRow[] {
  return Array.isArray(value) ? value.map(asRecord).filter(row => Object.keys(row).length) : []
}

export function numberValue(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value))) return Number(value)
  return null
}

export function dateValue(row: ResearchRow): string {
  const value = row.date ?? row.time ?? row.trade_date ?? row.signal_date ?? row.day
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}/.test(value) ? value.slice(0, 10) : ''
}

function markerValue(marker: ResearchMarker): SeriesMarker<Time> {
  if (marker.type === 'signal') return { time: marker.date, position: 'aboveBar', color: '#b46d1d', shape: 'circle', text: '信号' }
  if (marker.type === 'buy') return { time: marker.date, position: 'belowBar', color: '#DC2626', shape: 'arrowUp', text: '买' }
  return { time: marker.date, position: 'aboveBar', color: '#059669', shape: 'arrowDown', text: '卖' }
}

interface ResearchChartProps {
  dates: string[]
  lines: ResearchLine[]
  candles?: ResearchRow[]
  markers?: ResearchMarker[]
  referenceLines?: PriceReferenceLine[]
  baselinePrice?: number
  timestamps?: number[]
  intradaySpan?: '1d' | '5d'
  preserveViewport?: boolean
  showCandles?: boolean
  showVolume?: boolean
  volumeThresholds?: (number | null)[]
  selection?: ChartContext
  onPick?: (date: string) => void
  label: string
  height?: number
}

const priceText = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })

function chartDate(value: Time | undefined) {
  if (typeof value === 'string') return value
  if (value && typeof value === 'object') return `${value.year}-${String(value.month).padStart(2, '0')}-${String(value.day).padStart(2, '0')}`
  return undefined
}

function intradayTime(time: Time, withDate: boolean) {
  if (typeof time !== 'number') return chartDate(time) ?? ''
  const iso = new Date(time * 1000).toISOString()
  return withDate ? iso.slice(5, 16).replace('T', ' ') : iso.slice(11, 16)
}

export function ResearchChart({ dates, lines, candles, markers, referenceLines, baselinePrice, timestamps, intradaySpan,
  preserveViewport, showCandles = true, showVolume, volumeThresholds, selection, onPick, label, height = 300 }: ResearchChartProps) {
  const container = useRef<HTMLDivElement>(null)
  const band = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi>()
  const selectionRef = useRef(selection)
  const pick = useRef(onPick)
  const seriesRef = useRef<{
    candles?: ISeriesApi<'Candlestick'>; volume?: ISeriesApi<'Histogram'>; lines: ISeriesApi<'Line'>[]; threshold?: ISeriesApi<'Line'>
  }>({ lines: [] })
  const sizeRef = useRef(0)
  const [hover, setHover] = useState<Time>()
  selectionRef.current = selection
  pick.current = onPick

  function paintSelection() {
    const node = band.current
    const chart = chartRef.current
    if (!node || !chart || !container.current) return
    const current = selectionRef.current
    const start = current?.start_date ?? current?.date
    const end = current?.end_date ?? start
    const a = start ? chart.timeScale().timeToCoordinate(start) : null
    const b = end ? chart.timeScale().timeToCoordinate(end) : null
    if (a == null || b == null || Math.max(a, b) < 0 || Math.min(a, b) > chart.timeScale().width()) {
      node.style.display = 'none'
      return
    }
    const left = Math.max(0, Math.min(a, b) - 3)
    node.style.display = 'block'
    node.style.left = `${left}px`
    node.style.width = `${Math.max(5, Math.min(chart.timeScale().width(), Math.max(a, b) + 3) - left)}px`
  }

  useEffect(paintSelection, [selection])

  useEffect(() => {
    const node = container.current
    if (!node) return
    const plotHeight = () => window.matchMedia('(max-width: 720px)').matches
      ? Math.min(height, Math.max(125, Math.min(185, Math.floor(window.innerHeight * .175))))
      : height
    const chart = createChart(node, {
      width: Math.max(1, node.clientWidth),
      height: plotHeight(),
      layout: { background: { type: ColorType.Solid, color: '#FFFFFF' }, textColor: '#52525B', fontSize: 11 },
      grid: { vertLines: { color: '#F1F5F9' }, horzLines: { color: '#F1F5F9' } },
      crosshair: { mode: CrosshairMode.Normal },
      localization: { locale: 'zh-CN', timeFormatter: intradaySpan ? (time: Time) => intradayTime(time, true) : undefined },
      timeScale: { borderColor: '#E4E4E7', minBarSpacing: intradaySpan ? 0.2 : 1, rightOffset: 2, fixLeftEdge: true,
        timeVisible: Boolean(intradaySpan), secondsVisible: false,
        tickMarkMaxCharacterLength: intradaySpan === '5d' ? 11 : undefined,
        tickMarkFormatter: intradaySpan ? (time: Time) => intradayTime(time, intradaySpan === '5d') : undefined },
      rightPriceScale: { borderColor: '#E4E4E7', scaleMargins: { top: 0.12, bottom: showVolume ? 0.23 : 0.09 } },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: true },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    })
    chartRef.current = chart
    seriesRef.current = { lines: [] }
    sizeRef.current = 0
    chart.subscribeClick(event => {
      const date = chartDate(event.time)
      if (date) pick.current?.(date)
    })
    chart.subscribeCrosshairMove(event => setHover(event.time))
    chart.timeScale().subscribeVisibleLogicalRangeChange(paintSelection)
    const resize = () => {
      if (node.clientWidth > 0) {
        chart.resize(node.clientWidth, plotHeight())
        paintSelection()
      }
    }
    const observer = new ResizeObserver(resize)
    observer.observe(node)
    window.addEventListener('resize', resize)
    paintSelection()
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', resize)
      chart.remove()
      chartRef.current = undefined
    }
  }, [intradaySpan, showVolume, height])

  useEffect(() => {
    const chart = chartRef.current
    if (!chart) return
    const series = seriesRef.current
    const times: Time[] = timestamps ? timestamps as UTCTimestamp[] : dates
    const scale = chart.timeScale()
    const range = sizeRef.current && preserveViewport ? scale.getVisibleLogicalRange() : null
    const prices = baselinePrice == null ? referenceLines ?? []
      : [{ price: baselinePrice, label: '昨收', color: '#94A3B8' }, ...(referenceLines ?? [])]

    if (candles && showCandles) {
      series.candles ??= chart.addCandlestickSeries({
        upColor: '#DC2626', downColor: '#059669', borderVisible: false, wickUpColor: '#DC2626', wickDownColor: '#059669',
      })
      series.candles.setData(times.map((time, index) => {
        const row = candles[index]
        const open = numberValue(row.open)
        const high = numberValue(row.high)
        const low = numberValue(row.low)
        const close = numberValue(row.close)
        return open == null || high == null || low == null || close == null ? { time } : { time, open, high, low, close }
      }))
    } else if (series.candles) {
      chart.removeSeries(series.candles)
      series.candles = undefined
    }
    series.lines.splice(lines.length).forEach(line => chart.removeSeries(line))
    lines.forEach((line, index) => {
      const plot = series.lines[index] ??= chart.addLineSeries({ lineWidth: 2, priceLineVisible: false, lastValueVisible: false })
      plot.applyOptions({ color: line.color, priceFormat: { type: line.priceFormat ?? 'price', precision: 2, minMove: 0.01 } })
      plot.setData(times.map((time, point) => line.values[point] == null ? { time } : { time, value: line.values[point]! }))
    })
    const priceSeries = series.candles ?? series.lines[0]
    if (markers && !timestamps) {
      const available = new Set(dates)
      priceSeries?.setMarkers(markers.filter(marker => available.has(marker.date)).sort((a, b) => a.date.localeCompare(b.date)).map(markerValue))
    } else priceSeries?.setMarkers([])
    if (candles && showVolume) {
      if (!series.volume) {
        series.volume = chart.addHistogramSeries({ priceScaleId: 'volume', priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false })
        chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.79, bottom: 0.01 } })
      }
      series.volume.setData(times.map((time, index) => {
        const row = candles[index]
        const value = numberValue(row.volume ?? row.vol)
        return value === null ? { time } : {
          time, value, color: (numberValue(row.close) ?? 0) >= (numberValue(row.open) ?? 0) ? '#DC262680' : '#05966980',
        }
      }))
    } else if (series.volume) {
      chart.removeSeries(series.volume)
      series.volume = undefined
    }
    if (series.volume && volumeThresholds?.some(value => value != null)) {
      series.threshold ??= chart.addLineSeries({ priceScaleId: 'volume', color: '#6d4f9a', lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false })
      series.threshold.setData(times.map((time, index) => volumeThresholds[index] == null ? { time } : { time, value: volumeThresholds[index]! }))
    } else if (series.threshold) {
      chart.removeSeries(series.threshold)
      series.threshold = undefined
    }
    const priceLines = prices.map(({ price, label, color }) => priceSeries?.createPriceLine({
      price, color, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: label,
    }))
    const autoscaleInfoProvider: AutoscaleInfoProvider = original => {
      const info = original()
      if (!info?.priceRange || !prices.length) return info
      return { ...info, priceRange: {
        minValue: Math.min(info.priceRange.minValue, ...prices.map(line => line.price)),
        maxValue: Math.max(info.priceRange.maxValue, ...prices.map(line => line.price)),
      } }
    }
    priceSeries?.applyOptions({ autoscaleInfoProvider })
    const showingAll = range && range.from <= 0.5 && range.to >= sizeRef.current - 1
    if (times.length && (!range || (showingAll && times.length !== sizeRef.current))) {
      scale.fitContent()
    } else if (range && times.length) {
      const advance = range.to >= sizeRef.current - 1 ? Math.max(0, times.length - sizeRef.current) : 0
      scale.setVisibleLogicalRange({ from: range.from + advance, to: range.to + advance })
    }
    sizeRef.current = times.length
    paintSelection()
    return () => {
      if (chartRef.current !== chart) return
      priceLines.forEach(line => { if (line) priceSeries?.removePriceLine(line) })
    }
  }, [dates, timestamps, candles, lines, markers, referenceLines, baselinePrice, showCandles, showVolume,
    volumeThresholds, height, intradaySpan, preserveViewport])

  const index = timestamps ? (typeof hover === 'number' ? timestamps.indexOf(hover) : dates.length - 1)
    : dates.indexOf(chartDate(hover) ?? selection?.date ?? selection?.end_date ?? dates[dates.length - 1] ?? '')
  const row = candles?.[index]
  const stats = row ? (timestamps ? [['量', row.volume]] : [
    ['开', row.open], ['高', row.high], ['低', row.low], ['收', row.close],
    ['量', row.volume ?? row.vol],
  ]) : []
  return (
    <div>
      <div className="research-chart-legend font-num">
        {index >= 0 && <time>{timestamps ? intradayTime(timestamps[index] as UTCTimestamp, intradaySpan === '5d') : dates[index]}</time>}
        {stats.map(([name, value]) => numberValue(value) !== null && <span key={String(name)}>{String(name)} <strong>{priceText.format(numberValue(value)!)}</strong></span>)}
        {lines.map(line => <span key={line.label}><i style={{ background: line.color }} />{line.label}{index >= 0 && line.values[index] != null ? ` ${priceText.format(line.values[index]!)}${line.priceFormat === 'percent' ? '%' : ''}` : ''}</span>)}
        {referenceLines?.map(line => <span key={line.label}><i style={{ background: line.color }} />{line.label} {priceText.format(line.price)}</span>)}
        {baselinePrice != null && <span><i style={{ background: '#94A3B8' }} />昨收 {priceText.format(baselinePrice)}</span>}
        {volumeThresholds?.[index] != null && <span><i style={{ background: '#6d4f9a' }} />量能阈值 {priceText.format(volumeThresholds[index]!)}</span>}
      </div>
      <div className="research-chart-surface" role="img" aria-label={label}>
        <div ref={container} />
        <div ref={band} className="research-chart-selection" aria-hidden="true" />
      </div>
    </div>
  )
}
