import { useEffect, useRef } from 'react'
import { createChart, ColorType, CrosshairMode } from 'lightweight-charts'
import type { KlineBar } from '../api/client'

interface Props {
  data: KlineBar[]
  height?: number
}

export function KlineChart({ data, height = 360 }: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!containerRef.current || !data.length) return

    const chart = createChart(containerRef.current, {
      width: containerRef.current.clientWidth,
      height,
      layout: {
        background: { type: ColorType.Solid, color: '#FFFFFF' },
        textColor: '#52525B',
        fontFamily: '"JetBrains Mono", monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: '#F1F5F9' },
        horzLines: { color: '#F1F5F9' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
      },
      rightPriceScale: {
        borderColor: '#E4E4E7',
      },
      timeScale: {
        borderColor: '#E4E4E7',
        timeVisible: false,
      },
    })

    // China A-Share convention: Red up, Green down
    const candleSeries = chart.addCandlestickSeries({
      upColor: '#DC2626',
      downColor: '#059669',
      borderUpColor: '#DC2626',
      borderDownColor: '#059669',
      wickUpColor: '#DC2626',
      wickDownColor: '#059669',
    })

    candleSeries.setData(
      data.map((d) => ({
        time: d.time,
        open: d.open,
        high: d.high,
        low: d.low,
        close: d.close,
      }))
    )

    const ma5 = chart.addLineSeries({ color: '#1D4ED8', lineWidth: 1, title: 'MA5' })
    ma5.setData(data.map((d) => ({ time: d.time, value: d.ma5 })))

    const ma20 = chart.addLineSeries({ color: '#D97706', lineWidth: 1, title: 'MA20' })
    ma20.setData(data.map((d) => ({ time: d.time, value: d.ma20 })))

    const ma60 = chart.addLineSeries({ color: '#71717A', lineWidth: 1, title: 'MA60' })
    ma60.setData(data.map((d) => ({ time: d.time, value: d.ma60 })))

    chart.timeScale().fitContent()

    const handleResize = () => {
      if (containerRef.current) {
        chart.applyOptions({ width: containerRef.current.clientWidth })
      }
    }
    window.addEventListener('resize', handleResize)

    return () => {
      window.removeEventListener('resize', handleResize)
      chart.remove()
    }
  }, [data, height])

  return (
    <div className="relative w-full">
      <div className="mb-2 flex items-center gap-4 text-xs text-zinc-500">
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-full bg-[#1D4ED8]" /> MA5
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-full bg-[#D97706]" /> MA20
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-full bg-[#71717A]" /> MA60
        </span>
        <span className="ml-auto text-[11px] text-zinc-400">前复权日K · 红涨绿跌</span>
      </div>
      <div ref={containerRef} className="w-full" />
    </div>
  )
}
