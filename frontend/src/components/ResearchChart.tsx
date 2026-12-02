import { useEffect, useRef, useState } from 'react'
import { ColorType, CrosshairMode, createChart, type IChartApi, type SeriesMarker, type Time } from 'lightweight-charts'
import type { ChartContext } from '../api/client'

export type ResearchRow = Record<string, unknown>
export type ResearchLine = { label: string; color: string; values: (number | null)[]; priceFormat?: 'price' | 'percent' }
export type ResearchMarker = { date: string; type: 'signal' | 'buy' | 'sell' }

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
  if (marker.type === 'buy') return { time: marker.date, position: 'belowBar', color: '#bc4547', shape: 'arrowUp', text: '买' }
  return { time: marker.date, position: 'aboveBar', color: '#24816b', shape: 'arrowDown', text: '卖' }
}

interface ResearchChartProps {
  dates: string[]
  lines: ResearchLine[]
  candles?: ResearchRow[]
  markers?: ResearchMarker[]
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

export function ResearchChart({ dates, lines, candles, markers, showCandles = true, showVolume, volumeThresholds, selection, onPick, label, height = 300 }: ResearchChartProps) {
  const container = useRef<HTMLDivElement>(null)
  const band = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi>()
  const selectionRef = useRef(selection)
  const pick = useRef(onPick)
  const [hover, setHover] = useState<string>()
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
    if (!node || !dates.length) return
    const plotHeight = () => window.matchMedia('(max-width: 720px)').matches
      ? Math.min(height, Math.max(125, Math.min(185, Math.floor(window.innerHeight * .175))))
      : height
    const chart = createChart(node, {
      width: Math.max(1, node.clientWidth),
      height: plotHeight(),
      layout: { background: { type: ColorType.Solid, color: '#ffffff' }, textColor: '#5b6c66', fontSize: 11 },
      grid: { vertLines: { color: '#f0f3f1' }, horzLines: { color: '#edf1ef' } },
      crosshair: { mode: CrosshairMode.Normal },
      localization: { locale: 'zh-CN' },
      timeScale: { borderColor: '#e4ece7', minBarSpacing: 1, rightOffset: 2, fixLeftEdge: true },
      rightPriceScale: { borderColor: '#e4ece7', scaleMargins: { top: 0.12, bottom: showVolume ? 0.23 : 0.09 } },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: true },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
    })
    chartRef.current = chart
    const candleSeries = candles && showCandles ? chart.addCandlestickSeries({
      upColor: '#c04f51', downColor: '#24816b', borderVisible: false, wickUpColor: '#c04f51', wickDownColor: '#24816b',
    }) : undefined
    if (candleSeries && candles) {
      candleSeries.setData(dates.flatMap((time, index) => {
        const row = candles[index]
        const open = numberValue(row.open)
        const high = numberValue(row.high)
        const low = numberValue(row.low)
        const close = numberValue(row.close)
        return open === null || high === null || low === null || close === null
          ? [{ time }]
          : [{ time, open, high, low, close }]
      }))
    }
    const lineSeries = lines.map(line => {
      const series = chart.addLineSeries({
        lineWidth: 2, color: line.color, priceLineVisible: false, lastValueVisible: false,
        priceFormat: line.priceFormat === 'percent' ? { type: 'percent', precision: 2, minMove: 0.01 } : undefined,
      })
      series.setData(dates.map((time, index) => line.values[index] == null ? { time } : { time, value: line.values[index]! }))
      return series
    })
    if (markers?.length) {
      const available = new Set(dates)
      const series = candleSeries ?? lineSeries[0]
      series?.setMarkers(markers.filter(marker => available.has(marker.date)).sort((a, b) => a.date.localeCompare(b.date)).map(markerValue))
    }
    if (candles && showVolume) {
      const volume = chart.addHistogramSeries({ priceScaleId: 'volume', priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false })
      chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.79, bottom: 0.01 } })
      volume.setData(dates.map((time, index) => {
        const row = candles[index]
        const value = numberValue(row.volume ?? row.vol)
        return value === null ? { time } : {
          time, value, color: (numberValue(row.close) ?? 0) >= (numberValue(row.open) ?? 0) ? '#e7b2b3' : '#a5cfc2',
        }
      }))
      if (volumeThresholds?.some(value => value !== null)) {
        const threshold = chart.addLineSeries({ priceScaleId: 'volume', color: '#6d4f9a', lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false })
        threshold.setData(dates.map((time, index) => volumeThresholds[index] == null ? { time } : { time, value: volumeThresholds[index]! }))
      }
    }
    chart.timeScale().fitContent()
    chart.subscribeClick(event => {
      const date = chartDate(event.time)
      if (date) pick.current?.(date)
    })
    chart.subscribeCrosshairMove(event => setHover(chartDate(event.time)))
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
  }, [dates, candles, lines, markers, showCandles, showVolume, volumeThresholds, height])

  const index = dates.indexOf(hover ?? selection?.date ?? selection?.end_date ?? dates[dates.length - 1] ?? '')
  const row = candles?.[index]
  const stats = row ? [
    ['开', row.open], ['高', row.high], ['低', row.low], ['收', row.close],
    ['量', row.volume ?? row.vol],
  ] as const : []
  return (
    <div>
      <div className="research-chart-legend">
        {index >= 0 && <time>{dates[index]}</time>}
        {stats.map(([name, value]) => numberValue(value) !== null && <span key={name}>{name} <strong>{priceText.format(numberValue(value)!)}</strong></span>)}
        {lines.map(line => <span key={line.label}><i style={{ background: line.color }} />{line.label}{index >= 0 && line.values[index] != null ? ` ${priceText.format(line.values[index]!)}${line.priceFormat === 'percent' ? '%' : ''}` : ''}</span>)}
        {volumeThresholds?.[index] != null && <span><i style={{ background: '#6d4f9a' }} />量能阈值 {priceText.format(volumeThresholds[index]!)}</span>}
      </div>
      <div className="research-chart-surface" role="img" aria-label={label}>
        <div ref={container} />
        <div ref={band} className="research-chart-selection" aria-hidden="true" />
      </div>
    </div>
  )
}
