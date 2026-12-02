import { fmtPct, pctClass, type MarketRadar } from '../api/client'

export function RadarSummary({ radar }: { radar: MarketRadar }) {
  const sectors = (radar.top_sectors ?? []).filter((sector) => sector.name !== '行情暂不可用').slice(0, 5)
  const hasBreadth = radar.advancing + radar.declining + radar.flat > 0
  const sentimentColor = radar.sentiment_score >= 60 ? 'bg-red-50 ashare-up'
    : radar.sentiment_score < 40 ? 'bg-emerald-50 ashare-down' : 'bg-slate-100 text-zinc-700'
  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-zinc-600">
        {(hasBreadth || sectors.length > 0) && <span className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 font-semibold ${sentimentColor}`}>
          {radar.sentiment_label} <span className="font-num">{radar.sentiment_score} / 100</span>
        </span>}
        {[
          { label: '上涨', value: radar.advancing, color: 'ashare-up' },
          { label: '下跌', value: radar.declining, color: 'ashare-down' },
          { label: '涨停', value: radar.limit_up, color: 'ashare-up' },
          { label: '跌停', value: radar.limit_down, color: 'ashare-down' },
        ].map(({ label, value, color }) => <span key={label}>{label} <strong className={`font-num ${hasBreadth ? color : 'text-zinc-500'}`}>{hasBreadth ? value.toLocaleString('zh-CN') : '—'}</strong></span>)}
        {hasBreadth && radar.source === 'tencent_core_fallback' && <span className="text-zinc-500">腾讯核心样本</span>}
      </div>
      {sectors.length > 0 ? <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <span className="mr-1 text-zinc-600">领涨板块</span>
        {sectors.map(({ name, change_pct }) => <span key={name} className="inline-flex items-center gap-1.5 rounded-full border border-zinc-200 bg-slate-50 px-2 py-1">
          {name} <strong className={`font-num ${pctClass(change_pct)}`}>{fmtPct(change_pct)}</strong>
        </span>)}
      </div> : <p className="text-xs text-zinc-500">板块行情暂不可用</p>}
    </div>
  )
}
