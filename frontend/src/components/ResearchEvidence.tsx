import { useMemo, useState } from 'react'
import { ArrowDown, ArrowDownToLine, ArrowUp, ArrowUpDown, ArrowUpRight, BookOpenText, Braces, CandlestickChart, ChartNoAxesCombined, CircleAlert, LineChart, MoveHorizontal, Table2 } from 'lucide-react'
import type { ChartContext, RiskEvidence, TeamArtifact } from '../api/client'
import { humanizeStatusText, riskDomainLabel } from '../humanize'
import { holdingReferenceLines, type ChartHolding } from './QuickPriceChart'
import { ResearchChart, asRecord, asRows, dateValue, numberValue, type ResearchLine, type ResearchMarker, type ResearchRow } from './ResearchChart'

export const evidenceLabels: Record<string, string> = {
  kline: '区间行情', intraday: '分时行情', compare: '证券对比', event_study: '事件研究', strategy: '策略回测',
  strategy_draft: '策略规则', missing: '资料覆盖', explanation: '概念说明', market: '市场概览',
  portfolio: '持仓与风险', events: '事件时间线', reminder_draft: '提醒预览', holding_draft: '持仓记录预览',
  reminder: '提醒预览', holding: '持仓记录预览',
  variant: '策略版本对比', variant_compare: '策略版本对比', strategy_compare: '策略版本对比',
  table: '数据表格', metrics: '统计摘要',
}

const labels: Record<string, string> = {
  date: '交易日', time: '交易日', open: '开盘', high: '最高', low: '最低', close: '收盘', volume: '成交量', change_pct: '涨跌幅',
  signal_date: '信号日', entry_date: '买入日', exit_date: '卖出日', entry_open: '次日开盘', exit_close: '期末收盘', return_pct: '收益率',
  matched: '是否命中', complete: '观察期完整', overlap: '观察期重叠', row_id: '行标识', symbol: '证券', name: '名称',
  total_return_pct: '累计收益率', max_drawdown_pct: '最大回撤', benchmark_return_pct: '基准收益率', win_rate_pct: '胜率',
  trade_count: '已平仓笔数', closed_trades: '已平仓笔数', unrealized_pct: '未实现收益率', cumulative_return_pct: '累计收益率',
  opening_price: '开盘价', entry_price: '买入价', exit_price: '卖出价', quantity: '股数', shares: '股数', fee: '费用', fees: '费用',
  buy_fee: '买入费用', sell_fee: '卖出费用', pnl: '损益', status: '状态', reason: '原因', equity: '策略净值',
  timestamp: '截至时间', cash: '现金', benchmark: '基准', drawdown: '回撤', drawdown_pct: '回撤',
  requested_start: '请求起点', requested_end: '请求终点', actual_start: '首个有效交易日', actual_end: '末个有效交易日',
  start_date: '起始日期', end_date: '结束日期', actual_start_date: '首个有效交易日', actual_end_date: '末个有效交易日',
  requested_start_date: '请求起点', requested_end_date: '请求终点', source: '来源', fetched_at: '获取时间',
  pct_chg: '涨跌幅（%）', hit: '命中', overlap_count: '重叠样本数', complete_count: '完整样本数', incomplete_count: '未满期样本数',
  signal_count: '信号数', count: '样本数', mean_pct: '平均收益率', median_pct: '中位收益率', min_pct: '最低收益率', max_pct: '最高收益率',
  final_equity: '期末净值', total_fees: '总费用', bar_count: '有效行情根数', warmup_bars: '预热根数', coverage: '覆盖状态',
  as_of: '数据截至', adjustment: '复权口径', price_adjustment: '复权口径', currency: '币种', volume_unit: '成交量单位',
  observed_rows: '有效行情行数', requested_rows: '请求根数', frequency: '频率', data_version: '数据版本', snapshot_id: '数据快照',
  pe: '市盈率', pb: '市净率', up: '上涨家数', flat: '平盘家数', down: '下跌家数',
  initial_capital: '初始资金', position_pct: '仓位比例', hold_days: '持有交易日', commission_rate: '佣金率',
  min_commission: '最低佣金', stamp_duty_rate: '印花税率（小数）', slippage_pct: '滑点费率（小数）', multiplier: '量能倍数',
  window: '回看交易日', fast: '快线窗口', slow: '慢线窗口', recent_bars: '最近行情根数',
  market_value: '已知市值', weight_pct: '已知市值占比', quote_time: '报价时间', avg_cost: '每股成本',
  domain: '风险类别', detail: '数据说明', fetch_id: '核查记录', completeness: '资料覆盖', verdict: '核查结论',
  updated_at: '更新时间', stale: '需刷新', advancing: '上涨', declining: '下跌', limit_up: '涨停', limit_down: '跌停',
  field: '参数', before: '变更前', after: '变更后', side: '方向', price: '价格', amount: '金额', cause: '变动原因',
  after_return_pct: '变更后观察收益率', after_realized_pnl: '变更后成交损益', realized_pnl: '已实现损益',
  exit_at: '退出撮合时间', rolling: '滚动窗口', ma_windows: '均线窗口', fingerprint: '数据指纹', mode: '研究方式',
  combine: '入场条件关系', exit_combine: '退出条件关系', conditions: '入场条件', exit_conditions: '退出条件',
  threshold_pct: '收益率门槛（%）', lag: '时滞交易日', value: '数值',
  drawdown_peak: '回撤峰值日', drawdown_trough: '回撤谷值日', left: '实际值', right: '比较阈值',
  avg_price: '分时均价', avg_price_basis: '均价口径', mean_close: '平均收盘价', median_close: '收盘价中位数', vwap: '成交量加权收盘价',
  period_change_pct: '区间涨跌幅', first_open: '首日开盘价', first_close: '首日收盘价', last_close: '末日收盘价',
  period_high: '区间最高价', period_low: '区间最低价', period_high_date: '最高价日期', period_low_date: '最低价日期',
  max_drawdown_peak_date: '回撤峰值日', max_drawdown_trough_date: '回撤谷值日',
  avg_volume: '平均成交量', total_volume: '总成交量', latest_ma: '末日均线',
}

const conditionLabels: Record<string, string> = {
  breakout: '收盘价突破前期最高价', volume_ratio: '成交量超过前期均量',
  ma_cross_up: '快线上穿慢线', ma_cross_down: '快线下穿慢线',
  breakdown: '收盘价跌破前期最低价', above_ma: '收盘价在均线之上', below_ma: '收盘价在均线之下',
  return_above: '区间涨幅高于阈值', return_below: '区间涨幅低于阈值', compare: '自定义比较条件',
}

const colors = ['#1D4ED8', '#0369A1', '#AC7526', '#A15180', '#64748B']
const formatNumber = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 })
const text = (value: unknown) => typeof value === 'string' || typeof value === 'number' ? String(value) : ''
const displayValues: Record<string, string> = {
  qfq: '前复权', hfq: '后复权', none: '不复权', daily: '日频', CNY: '人民币',
  turnover: '成交量加权', sample_mean: '分钟价格算术平均',
  complete: '完整', partial: '部分', empty: '空', incomplete: '未达到完整观察期', gap: '观察期有缺口',
  BUY: '买入', SELL: '卖出', signal_removed: '信号被筛除', signal_added: '新增信号', position_path: '持仓路径变化',
  open: '开盘', close: '收盘', all: '同时满足', any: '至少满足一条',
  strategy: '模拟交易', event: '事件检验', chart: '区间行情',
}

function cellText(value: unknown, key = ''): string {
  if (value == null) return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'number') {
    if (['commission_rate', 'stamp_duty_rate', 'slippage_pct'].includes(key)) return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 8 }).format(value)
    return formatNumber.format(value) + (key.endsWith('_pct') ? '%' : '')
  }
  if (Array.isArray(value)) return value.map(item => cellText(item)).join('、') || '—'
  if (typeof value === 'object') return Object.entries(asRecord(value)).map(([name, item]) => `${labels[name] ?? name} ${cellText(item, name)}`).join(' · ')
  return displayValues[String(value)] ?? humanizeStatusText(String(value))
}

function sortedRows(value: unknown) {
  return [...new Map(asRows(value).filter(dateValue).map(row => [dateValue(row), row])).values()].sort((a, b) => dateValue(a).localeCompare(dateValue(b)))
}

function rowReturns(rows: ResearchRow[]) {
  return rows.flatMap(row => {
    const value = numberValue(row.return_pct ?? row.forward_return_pct ?? row.holding_return_pct)
    return value === null ? [] : [value]
  })
}

function numericList(value: unknown) {
  return Array.isArray(value) ? value.flatMap(item => numberValue(item) ?? []) : []
}

type MetricCard = { label: string; value: string; note?: string; tone?: 'neutral' | 'up' | 'down' | 'accent' }

function MetricCardsGrid({ items }: { items: MetricCard[] }) {
  return <dl className="research-kpi-grid">
    {items.map((item, index) => <div key={index} className="research-kpi-card">
      <dt>{item.label}</dt>
      <dd className="font-num" data-tone={item.tone || 'neutral'}>{item.value}</dd>
      {item.note && <small className="font-num">{item.note}</small>}
    </div>)}
  </dl>
}

function klineCards(stats: ResearchRow, start: string, end: string): MetricCard[] {
  const cards: MetricCard[] = []
  const rangeNote = (first: string, last: string) => first && last ? first + ' 至 ' + last : undefined
  const yuan = (value: number) => formatNumber.format(value) + ' 元'
  const change = numberValue(stats.period_change_pct)
  const mean = numberValue(stats.mean_close)
  const median = numberValue(stats.median_close)
  const vwap = numberValue(stats.vwap)
  const last = numberValue(stats.last_close)
  const first = numberValue(stats.first_close)
  const drawdown = numberValue(stats.max_drawdown_pct)
  if (change != null) cards.push({
    label: '区间涨跌幅', value: (change > 0 ? '+' : '') + formatNumber.format(change) + '%',
    tone: change > 0 ? 'up' : change < 0 ? 'down' : 'neutral', note: rangeNote(start, end),
  })
  if (mean != null) cards.push({ label: '平均收盘价', value: yuan(mean), note: median != null ? '中位数 ' + yuan(median) : undefined })
  if (vwap != null) cards.push({ label: '加权均价 VWAP', value: yuan(vwap), note: '成交量加权' })
  if (last != null) cards.push({ label: '末日收盘', value: yuan(last), note: first != null ? '首日 ' + yuan(first) : undefined })
  const averages = Object.entries(asRecord(stats.latest_ma))
    .sort(([a], [b]) => Number(a.slice(2)) - Number(b.slice(2)))
    .flatMap(([key, raw]) => {
      const value = numberValue(raw)
      return /^ma\d+$/i.test(key) && value != null ? [key.toUpperCase() + ' ' + formatNumber.format(value)] : []
    })
  const primaryIndex = averages.findIndex(value => value.startsWith('MA5 '))
  const [primary] = averages.splice(Math.max(0, primaryIndex), 1)
  if (primary) cards.push({ label: '最新均线', value: primary, note: averages.join(' / ') || undefined })
  if (drawdown != null) cards.push({
    label: '最大回撤', value: drawdown > 0 ? '-' + formatNumber.format(drawdown) + '%' : '0%',
    tone: drawdown > 0 ? 'down' : 'neutral',
    note: rangeNote(text(stats.max_drawdown_peak_date), text(stats.max_drawdown_trough_date)),
  })
  return cards
}

const tableColumns = (rows: ResearchRow[], columns: string[] = []) => [...new Set([...columns, ...rows.flatMap(Object.keys)])]
const tableDate = (row: ResearchRow) => dateValue(row) || dateValue({ date: row['日期'] ?? row['交易日'] })

function downloadCsv(filename: string, columns: string[], rows: ResearchRow[]) {
  const escapeCell = (value: unknown) => {
    const cell = value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value)
    return /[",\n\r]/.test(cell) ? '"' + cell.replace(/"/g, '""') + '"' : cell
  }
  const csv = [columns, ...rows.map(row => columns.map(key => row[key]))]
    .map(row => row.map(escapeCell).join(',')).join('\r\n')
  const url = URL.createObjectURL(new Blob(['\uFEFF', csv], { type: 'text/csv;charset=utf-8' }))
  const download = document.createElement('a')
  download.href = url
  download.download = filename
  download.click()
  setTimeout(() => URL.revokeObjectURL(url), 0)
}

function ResearchTable({ title, rows, columns, onPick, selected, sortable }: {
  title: string
  rows: ResearchRow[]
  columns?: string[]
  onPick?: (date: string) => void
  selected?: ChartContext
  sortable?: boolean
}) {
  const [page, setPage] = useState(0)
  const [sort, setSort] = useState<{ key: string; ascending: boolean }>()
  const orderedColumns = tableColumns(rows, columns)
  const dataRows = rows.filter(row => Object.keys(row).length)
  if (sort) dataRows.sort((left, right) => {
    const a = left[sort.key]
    const b = right[sort.key]
    if (a == null || b == null) return Number(a == null) - Number(b == null)
    const aNumber = numberValue(a)
    const bNumber = numberValue(b)
    const order = aNumber != null && bNumber != null ? aNumber - bNumber : String(a).localeCompare(String(b), 'zh-CN', { numeric: true })
    return sort.ascending ? order : -order
  })
  const pageSize = 80
  const lastPage = Math.max(0, Math.ceil(dataRows.length / pageSize) - 1)
  const activePage = Math.min(page, lastPage)
  if (!orderedColumns.length) return <p className="research-muted">当前没有可展示的记录。</p>
  return (
    <>
      <div className="research-table-scroll" role="region" tabIndex={0} aria-label={title}>
      <table className="research-table font-num">
        <caption className="sr-only">{title}</caption>
        <thead><tr>{onPick && <th scope="col">选择</th>}{orderedColumns.map(key => {
          const label = sortable ? key : labels[key] ?? key.toUpperCase()
          const direction = sort?.key === key ? sort.ascending ? 'ascending' : 'descending' : undefined
          const Icon = direction === 'ascending' ? ArrowUp : direction === 'descending' ? ArrowDown : ArrowUpDown
          return <th scope="col" key={key} aria-sort={direction}>{sortable ? <button type="button" className="research-sort-column"
            onClick={() => { setSort({ key, ascending: sort?.key !== key || !sort.ascending }); setPage(0) }}>{label}<Icon size={12} aria-hidden="true" /></button> : label}</th>
        })}</tr></thead>
        <tbody>{dataRows.slice(activePage * pageSize, (activePage + 1) * pageSize).map((row, index) => {
          const date = sortable ? tableDate(row) : dateValue(row)
          const active = Boolean(date && (date === selected?.date || (selected?.start_date && selected.end_date && date >= selected.start_date && date <= selected.end_date)))
          return <tr key={index} className={active ? 'row-selected' : undefined}>
            {onPick && <td>{date && <button type="button" aria-label={`选择 ${date}`} aria-pressed={active} onClick={() => onPick(date)}>{date}</button>}</td>}
            {orderedColumns.map(key => <td key={key}>{(key === 'url' || key === 'link') && /^https?:\/\//i.test(text(row[key])) ?
              <a href={text(row[key])} target="_blank" rel="noreferrer">原文<ArrowUpRight size={11} /></a> : cellText(row[key], key)}</td>)}
          </tr>
        })}</tbody>
      </table>
      </div>
      {lastPage > 0 && <div className="research-pagination"><button className="research-secondary" type="button" disabled={activePage === 0} onClick={() => setPage(activePage - 1)}>上一页</button>
        <span className="font-num">{activePage * pageSize + 1}–{Math.min((activePage + 1) * pageSize, dataRows.length)} / {dataRows.length} 行</span>
        <button className="research-secondary" type="button" disabled={activePage === lastPage} onClick={() => setPage(activePage + 1)}>下一页</button></div>}
    </>
  )
}

function EvidenceSection({ title, rows, columns, exportName, onPick, selected }: {
  title: string
  rows: ResearchRow[]
  columns?: string[]
  exportName?: string
  onPick?: (date: string) => void
  selected?: ChartContext
}) {
  return <section className="research-block">
    <div className="research-block-header"><h3>{title}</h3>
      {rows.length > 0 && exportName && <button type="button" className="research-secondary"
        onClick={() => downloadCsv(exportName, tableColumns(rows, columns), rows)}><ArrowDownToLine size={14} />导出 CSV</button>}
    </div>
    <ResearchTable title={title} rows={rows} columns={columns} onPick={onPick} selected={selected} sortable={Boolean(exportName)} />
  </section>
}

function metricRows(title: string, values: ResearchRow) {
  return Object.entries(values).filter(([, value]) => value == null || typeof value !== 'object')
    .map(([name, value]) => ({ [title]: labels[name] ?? name, '数值': value == null && name.startsWith('win_rate') ? '无已平仓样本' : cellText(value, name) }))
}

function comparisonMetrics(before: ResearchRow, after: ResearchRow) {
  return [...new Set([...Object.keys(before), ...Object.keys(after)])].filter(key => typeof before[key] !== 'object' || typeof after[key] !== 'object')
    .map(key => ({ '指标': labels[key] ?? key, before: cellText(before[key], key), after: cellText(after[key], key) }))
}

function BarBreakdown({ title, rows }: { title: string; rows: { label: string; value: number; display?: string; color: string }[] }) {
  const highest = Math.max(...rows.map(row => row.value))
  return <div role="img" aria-label={title} className="research-breakdown">
    {rows.map(row => <div key={row.label}><span>{row.label}</span><div><i style={{ width: `${highest > 0 ? row.value / highest * 100 : 0}%`, background: row.color }} /></div><strong>{row.display ?? formatNumber.format(row.value)}</strong></div>)}
  </div>
}

function EventTimeline({ rows, onPick }: { rows: ResearchRow[]; onPick: (date: string) => void }) {
  return <ol className="research-timeline">{rows.map((row, index) => {
    const date = dateValue(row)
    const href = text(row.url ?? row.link)
    return <li key={index}>
      {date && <button type="button" className="research-secondary" onClick={() => onPick(date)}>{date}</button>}
      <div><strong>{cellText(row.title ?? row.name)}</strong><p>{cellText(row.source)}</p>
        {/^https?:\/\//i.test(href) && <a href={href} rel="noreferrer" target="_blank">查看原文<ArrowUpRight size={12} /></a>}</div>
    </li>
  })}</ol>
}

function ConceptExample({ result }: { result: ResearchRow }) {
  const rows = asRows(result.example)
  const values = rows.flatMap(row => typeof row.date === 'string' && numberValue(row.value) !== null ? [{ label: row.date, value: numberValue(row.value)!, color: colors[0] }] : [])
  if (!rows.length && !result.formula) return null
  const highest = values.length ? Math.max(...values.map(row => row.value)) : null
  const lowestAfterHighest = highest == null ? null : Math.min(...values.slice(values.findIndex(row => row.value === highest)).map(row => row.value))
  return <section className="research-block">
    <h3>{result.source === '假设数据' ? '假设数据示例' : '明细'}</h3>
    {!!result.formula && <p className="research-formula">{text(result.formula)}</p>}
    {values.length > 0 && <BarBreakdown title="假设净值变化" rows={values.map(row => ({
      ...row, label: row.value === highest ? `${row.label} · 峰值` : row.value === lowestAfterHighest ? `${row.label} · 谷值` : row.label,
      color: row.value === lowestAfterHighest ? colors[2] : colors[0],
    }))} />}
    {rows.length > 0 && <ResearchTable title="明细" rows={rows} />}
  </section>
}

function ResearchReview({ review }: { review: ResearchRow }) {
  const status = humanizeStatusText(text(review.status))
  const content = humanizeStatusText(text(review.text ?? review.message ?? review.summary))
  if (!status && !content) return null
  return <section className="research-block">
    <h3>AgentTeams 复核</h3>
    {content && <p className="research-muted research-review-text">{content}</p>}
    <dl className="research-kv">
      {status && <div><dt>状态</dt><dd>{status}</dd></div>}
      {review.evidence_reads != null && <div><dt>证据读取次数</dt><dd>{cellText(review.evidence_reads)}</dd></div>}
      {review.evidence_id != null && <div><dt>证据引用</dt><dd>{cellText(review.evidence_id)}</dd></div>}
    </dl>
  </section>
}

function ReturnsDistribution({ observation, benchmark }: { observation: number[]; benchmark: number[] }) {
  const values = [...observation, ...benchmark]
  if (!values.length) return <p className="research-muted">没有完整观察期的收益样本。</p>
  const lowest = Math.min(0, ...values)
  const highest = Math.max(0, ...values)
  const width = Math.max(1, Math.ceil((highest - lowest) / 9))
  const start = Math.floor(lowest / width) * width
  const count = Math.floor((highest - start) / width) + 1
  const bars = Array.from({ length: count }, (_, index) => ({
    label: `${formatNumber.format(start + index * width)}%`,
    sample: observation.filter(value => Math.floor((value - start) / width) === index).length,
    baseline: benchmark.filter(value => Math.floor((value - start) / width) === index).length,
  }))
  return (
    <>
      <p className="research-muted">信号样本 {observation.length} · 参照样本 {benchmark.length} · 每柱宽 {width} 个百分点；柱高为各组内占比。</p>
      <div aria-label="事件后收益分布" role="img" className="research-histogram">
        {bars.map(bar => <div key={bar.label} title={`${bar.label} 起／信号 ${bar.sample}／参照 ${bar.baseline}`}><span>
          <i style={{ height: `${observation.length ? bar.sample / observation.length * 100 : 0}%` }} />
          <i style={{ height: `${benchmark.length ? bar.baseline / benchmark.length * 100 : 0}%` }} />
        </span><small>{bar.label}</small></div>)}
      </div>
      <div className="research-chart-legend"><span><i style={{ background: colors[0] }} />信号样本</span><span><i style={{ background: colors[1] }} />参照样本</span></div>
      <details><summary>分布数据表</summary><ResearchTable rows={bars.map(bar => ({ '区间起点': bar.label, '信号样本': bar.sample, '参照样本': bar.baseline }))} title="收益分布数据表" /></details>
    </>
  )
}

function RuleEditor({ spec, onRun, busy }: { spec: ResearchRow; onRun: (spec: ResearchRow) => void; busy: boolean }) {
  const [next, setNext] = useState(() => spec.mode === 'strategy' ? {
    commission_rate: 0.00025, min_commission: 5, stamp_duty_rate: 0.0005, slippage_pct: 0.001, ...spec,
  } as ResearchRow : spec)
  const entry = asRows(next.conditions)
  const exits = asRows(next.exit_conditions)
  const keys = next.mode === 'strategy' ? ['hold_days', 'position_pct', 'initial_capital', 'commission_rate', 'min_commission', 'stamp_duty_rate', 'slippage_pct'] : ['hold_days']
  const onField = (key: string, value: string) => setNext(current => ({ ...current, [key]: value.trim() ? Number(value) : null }))
  const updateCondition = (group: string, index: number, values: ResearchRow) =>
    setNext(current => ({ ...current, [group]: asRows(current[group]).map((row, i) => i === index ? { ...row, ...values } : row) }))

  return (
    <form className="research-rule-form" onSubmit={event => { event.preventDefault(); onRun(next) }}>
      {([['conditions', 'combine', entry], ['exit_conditions', 'exit_combine', exits]] as const).map(([group, combination, conditions]) => conditions.length > 0 && <div key={group} className="research-rule-form">
        {conditions.length > 1 && <label>{labels[combination]}<span><select value={text(next[combination]) || 'all'} onChange={event => setNext(current => ({ ...current, [combination]: event.target.value }))}>
          <option value="all">同时满足</option><option value="any">至少满足一条</option>
        </select></span></label>}
        {conditions.map((condition, index) => <fieldset key={index}>
          <legend>{group === 'conditions' ? '入场' : '退出'} · {conditionLabels[text(condition.kind)] ?? cellText(condition.kind)}</legend>
          <div className="research-rule-grid">{['window', 'fast', 'slow', 'multiplier', 'threshold_pct'].filter(key => condition[key] != null).map(key => (
            <label key={key}>{labels[key]}<input type="number" min={key === 'threshold_pct' ? -100 : key === 'multiplier' ? 0.0001 : 1} max={key === 'threshold_pct' ? 10000 : key === 'multiplier' ? 1000 : 500}
              step={key === 'multiplier' || key === 'threshold_pct' ? 'any' : '1'} required value={text(condition[key])} onChange={event => updateCondition(group, index, { [key]: Number(event.target.value) })} /></label>
          ))}
          {condition.kind === 'compare' && (['left', 'right'] as const).map((side, sideIndex) => {
            const operand = asRecord(condition[side])
            return ['window', 'lag', 'multiplier', 'value'].filter(key => operand[key] != null).map(key => <label key={`${side}.${key}`}>{sideIndex ? '右侧' : '左侧'}{labels[key]}<input type="number" step={key === 'window' || key === 'lag' ? '1' : 'any'} min={key === 'lag' ? 0 : key === 'window' ? 1 : undefined}
              required value={text(operand[key])} onChange={event => updateCondition(group, index, { [side]: { ...operand, [key]: Number(event.target.value) } })} /></label>)
          })}</div>
        </fieldset>)}
      </div>)}
      <div className="research-rule-grid">
        {keys.map(key => (
          <label key={key}>{key === 'hold_days' && next.mode === 'event' ? '观察交易日' : labels[key]}<input type="number"
            step={key === 'hold_days' ? '1' : 'any'} min={key === 'hold_days' || key === 'initial_capital' ? 1 : key === 'position_pct' ? 0.01 : 0}
            max={key === 'position_pct' ? 100 : key === 'hold_days' ? 500 : undefined}
            required={key !== 'hold_days' || !exits.length} value={text(next[key])} onChange={event => onField(key, event.target.value)} /></label>
        ))}
        {next.mode === 'strategy' && <label>退出撮合时间<span><select value={text(next.exit_at) || 'close'} onChange={event => setNext(current => ({ ...current, exit_at: event.target.value }))}>
          <option value="close">收盘</option><option value="open">开盘</option>
        </select></span></label>}
      </div>
      <button className="research-primary" type="submit" disabled={busy}>{next.mode === 'strategy' ? '运行此规则' : '用新条件检验'}<ArrowUpRight size={15} /></button>
    </form>
  )
}

function pathLines(rows: ResearchRow[], fields: { label: string; keys: string[]; color: string; percent?: boolean }[]): ResearchLine[] {
  return fields.map(field => ({
    label: field.label,
    color: field.color,
    priceFormat: field.percent ? 'percent' as const : undefined,
    values: rows.map(row => numberValue(row[field.keys.find(key => row[key] != null) ?? ''])),
  })).filter(line => line.values.some(value => value !== null))
}

const priceFields = [{ label: '收盘价', keys: ['close'], color: colors[0] }]
const equityFields = [
  { label: '策略', keys: ['equity', 'value', 'portfolio_value', 'nav', 'strategy_equity'], color: colors[0] },
  { label: '同期持有基准', keys: ['benchmark_equity', 'benchmark', 'benchmark_value', 'benchmark_nav'], color: colors[1] },
]
const drawdownFields = [
  { label: '策略回撤', keys: ['drawdown_pct', 'drawdown'], color: colors[2], percent: true },
  { label: '基准回撤', keys: ['benchmark_drawdown_pct', 'benchmark_drawdown'], color: colors[1], percent: true },
]

export const isResearchArtifact = (artifact: TeamArtifact) => artifact.artifact_type === 'research'

export interface ResearchViewOptions {
  priceStyle?: 'line' | 'candles'
  showMa?: boolean
  windowSize?: number
}

export function ResearchEvidence({ artifact, selection, options = {}, onSelection, onOptions, onAsk, onRun, busy, holding }: {
  artifact: TeamArtifact
  selection?: ChartContext
  options?: ResearchViewOptions
  onSelection: (selection?: ChartContext) => void
  onOptions: (options: ResearchViewOptions) => void
  onAsk: (context: ChartContext, symbol?: string) => void
  onRun: (spec: ResearchRow) => void
  busy: boolean
  holding?: ChartHolding
}) {
  const [tab, setTab] = useState<'view' | 'data' | 'sources'>('view')
  const { priceStyle = 'candles', showMa = true, windowSize = 0 } = options
  const [rangeStart, setRangeStart] = useState<string>()
  const [selectRange, setSelectRange] = useState(false)
  const referenceLines = useMemo(() => holdingReferenceLines(holding), [holding?.avg_cost, holding?.stop_loss_price, holding?.take_profit_price])
  const payload = artifact.payload
  const result = asRecord(payload.result ?? payload.research ?? payload)
  const meta = asRecord(result.metadata ?? payload.metadata ?? result.meta)
  const spec = asRecord(result.spec ?? payload.spec)
  const kind = text(payload.kind || result.kind) || 'missing'
  const structuredView = kind === 'table' || kind === 'metrics'
  const symbol = text(meta.symbol || spec.symbol || payload.symbol)
  const intraday = asRecord(result.intraday)
  const minutePoints = useMemo(() => {
    const points = new Map<number, ResearchRow>()
    for (const row of asRows(intraday.points)) {
      const timestamp = numberValue(row.timestamp)
      if (timestamp != null && numberValue(row.price) != null) points.set(timestamp, row)
    }
    return [...points].sort(([a], [b]) => a - b)
      .map(([timestamp, row]): ResearchRow & { timestamp: number } => ({ ...row, timestamp }))
  }, [intraday.points])
  const minuteLines = useMemo(() => pathLines(minutePoints.map(point => ({
    ...point, vwap: point.avg_price_basis === 'turnover' ? point.avg_price : null,
  })), [
    { label: '分时价格', keys: ['price'], color: colors[0] },
    { label: '成交量加权均价', keys: ['vwap'], color: colors[2] },
  ]), [minutePoints])
  const intradayQuote = asRecord(intraday.quote)
  const minuteBaseline = spec.span !== '5d' && intradayQuote.date === minutePoints[minutePoints.length - 1]?.date
    ? numberValue(intradayQuote.prev_close) ?? undefined : undefined
  const bars = useMemo(() => sortedRows(result.bars ?? result.price_bars), [result.bars, result.price_bars])
  const chartBars = useMemo(() => windowSize ? bars.slice(-windowSize) : bars, [bars, windowSize])
  const dates = useMemo(() => chartBars.map(dateValue), [chartBars])
  const thresholdByDate = useMemo(() => new Map(asRows(result.condition_rows).map(row => [dateValue(row), asRows(row.conditions)])), [result.condition_rows])
  const priceThresholds = useMemo(() => dates.map(date => numberValue(thresholdByDate.get(date)?.find(condition => condition.kind === 'breakout')?.right)), [dates, thresholdByDate])
  const volumeThresholds = useMemo(() => dates.map(date => numberValue(thresholdByDate.get(date)?.find(condition => condition.kind === 'volume_ratio')?.right)), [dates, thresholdByDate])
  const maKeys = useMemo(() => [...new Set(chartBars.flatMap(Object.keys).filter(key => /^ma\d+$/i.test(key)))].sort((a, b) => Number(a.slice(2)) - Number(b.slice(2))), [chartBars])
  const barLines = useMemo(() => [...pathLines(chartBars, [
    ...(priceStyle === 'line' ? priceFields : []),
    ...(showMa ? maKeys.map((key, index) => ({ label: key.toUpperCase(), color: colors[(index + 1) % colors.length], keys: [key] })) : []),
  ]), ...(priceThresholds.some(value => value !== null) ? [{ label: '价格突破线', color: '#ab6c25', values: priceThresholds }] : [])], [chartBars, maKeys, priceThresholds, showMa, priceStyle])
  const backtest = asRecord(result.backtest ?? payload.backtest)
  const eventStudy = asRecord(result.event_study)
  const trades = asRows(backtest.trades)
  const signalRows = asRows(result.signals)
  const markers = useMemo(() => {
    const markers: ResearchMarker[] = []
    if (Array.isArray(result.signals)) for (const signal of result.signals) {
      const date = typeof signal === 'string' ? signal : dateValue(asRecord(signal))
      if (date) markers.push({ date, type: 'signal' })
    }
    for (const trade of asRows(backtest.trades)) {
      const buy = text(trade.entry_date ?? trade.buy_date)
      const sell = text(trade.exit_date ?? trade.sell_date)
      if (buy) markers.push({ date: buy, type: 'buy' })
      if (sell) markers.push({ date: sell, type: 'sell' })
      if (!buy && !sell && (trade.side === 'BUY' || trade.side === 'SELL') && dateValue(trade)) {
        markers.push({ date: dateValue(trade), type: trade.side === 'BUY' ? 'buy' : 'sell' })
      }
    }
    return markers
  }, [result.signals, backtest.trades])
  const equity = useMemo(() => sortedRows(backtest.equity_curve ?? result.equity_curve), [backtest.equity_curve, result.equity_curve])
  const equityDates = useMemo(() => equity.map(dateValue), [equity])
  const equityLines = useMemo(() => pathLines(equity, equityFields), [equity])
  const drawdownLines = useMemo(() => pathLines(equity, drawdownFields), [equity])

  const comparison = asRecord(result.comparison ?? payload.comparison)
  const compareRaw = result.series ?? comparison.series
  const compareData = result.compare_rows ?? (structuredView ? undefined : result.rows) ?? comparison.rows ?? result.normalized_rows
  const compareRows = useMemo(() => {
    const nested = asRows(compareRaw).filter(series => Array.isArray(series.values))
    if (!nested.length) return sortedRows(compareData)
    const merged = new Map<string, ResearchRow>()
    nested.forEach((series, index) => {
      const key = text(series.symbol) || `series_${index}`
      for (const value of asRows(series.values)) {
        const date = dateValue(value)
        if (!date) continue
        const row = merged.get(date) ?? { date }
        row[key] = value.value
        merged.set(date, row)
      }
    })
    return [...merged.values()].sort((a, b) => dateValue(a).localeCompare(dateValue(b)))
  }, [compareData, compareRaw])
  const compareDates = useMemo(() => compareRows.map(dateValue), [compareRows])
  const compareLines = useMemo(() => {
    if (Array.isArray(compareRaw) && compareRaw.length) {
      const series = asRows(compareRaw)
      if (series.some(item => typeof item.key === 'string')) {
        return pathLines(compareRows, series.map((item, index) => ({ label: text(item.label ?? item.name ?? item.symbol ?? item.key), keys: [text(item.key)], color: colors[index % colors.length] })))
      }
      if (series.some(item => Array.isArray(item.values))) {
        return pathLines(compareRows, series.map((item, index) => ({
          label: text(item.name ?? item.symbol) || `序列 ${index + 1}`, keys: [text(item.symbol) || `series_${index}`], color: colors[index % colors.length],
        })))
      }
    }
    const fields = [...new Set(compareRows.flatMap(Object.keys))].filter(key => /^(value_|norm_|[03689]\d{5}|strategy|base|variant|left|right|a_value|b_value)/.test(key))
    return pathLines(compareRows, fields.map((key, index) => ({ label: key.replace(/^(value_|norm_)/, ''), keys: [key], color: colors[index % colors.length] })))
  }, [compareRaw, compareRows])
  const observations = asRows(eventStudy.observations ?? eventStudy.samples ?? eventStudy.events ?? eventStudy.event_rows)
  const reference = asRows(eventStudy.baseline_samples ?? eventStudy.baseline ?? eventStudy.baseline_rows ?? eventStudy.benchmark)
  const observationReturns = numericList(eventStudy.returns_pct ?? eventStudy.signal_returns_pct)
  const benchmarkReturns = numericList(eventStudy.baseline_returns_pct ?? eventStudy.benchmark_returns_pct)
  const conditionRows = asRows(result.condition_rows)
  const unfilled = asRows(backtest.unfilled)
  const summary = humanizeStatusText(text(payload.summary ?? result.summary))
  const warnings = [result.warnings, payload.warnings, result.missing_sources, result.missing, payload.missing, meta.coverage_notes].flatMap(value => Array.isArray(value) ? value : value ? [value] : [])
  const tradingStart = text(meta.actual_start ?? meta.actual_start_date ?? meta.actual_first_date ?? bars[0]?.date ?? bars[0]?.time ?? minutePoints[0]?.date)
  const finalBar = bars[bars.length - 1]
  const tradingEnd = text(meta.actual_end ?? meta.actual_end_date ?? meta.actual_last_date ?? finalBar?.date ?? finalBar?.time ?? minutePoints[minutePoints.length - 1]?.date)
  const stats = asRecord(result.stats)
  const klineSummaryCards = kind === 'kline' ? klineCards(stats, text(stats.actual_start) || tradingStart, text(stats.actual_end) || tradingEnd) : []
  const metricsCards = asRows(result.metrics_cards).flatMap((item): MetricCard[] => {
    const label = text(item.label)
    if (!label || item.value == null) return []
    const { tone } = item
    return [{
      label, value: typeof item.value === 'number' ? formatNumber.format(item.value) : text(item.value),
      note: text(item.note) || undefined,
      tone: tone === 'up' || tone === 'down' || tone === 'accent' ? tone : 'neutral',
    }]
  })
  const explicitColumns = Array.isArray(result.columns) ? result.columns.filter((column): column is string => typeof column === 'string' && column.trim().length > 0) : undefined
  const tableRows = structuredView ? asRows(result.rows) : []
  const footnotes = Array.isArray(result.footnotes) ? result.footnotes.map(value => cellText(value)).filter(Boolean) : []
  const specimens = asRows(result.specimens)
  const sources = [...new Set([result.sources, payload.sources, meta.sources, meta.source, result.source, ...specimens.map(item => item.source)]
    .flatMap(value => Array.isArray(value) ? value : value ? [value] : []))]
  const metrics = asRecord(backtest.metrics ?? result.metrics)
  const showRules = spec.mode === 'event' || spec.mode === 'strategy'
  const pointFor = (date: string, metric = '日线') => {
    if (!selectRange) onSelection({ date, metric })
    else if (!rangeStart) {
      setRangeStart(date)
      onSelection({ date, metric })
    } else {
      onSelection({ start_date: rangeStart < date ? rangeStart : date, end_date: rangeStart < date ? date : rangeStart, metric })
      setRangeStart(undefined)
      setSelectRange(false)
    }
  }
  const askSelected = () => onAsk(selection ?? { start_date: tradingStart || undefined, end_date: tradingEnd || undefined, metric: evidenceLabels[kind] }, symbol)
  const genericRows = asRows(result.summary_rows ?? result.holdings ?? result.sectors ?? result.events ?? result.table ?? (kind !== 'compare' && !structuredView ? result.rows : undefined))
  const comparisonRows = asRows(comparison.metrics ?? comparison.summary ?? result.comparison_rows ?? result.metrics_rows ?? result.snapshots)
  const compareSummary = asRows(compareRaw).map(row => ({ symbol: row.symbol, name: row.name, return_pct: row.return_pct }))
  const sectors = [...asRows(result.top_sectors), ...asRows(result.bottom_sectors)].filter(row => row.name !== '行情暂不可用')
  const breadth = [['上涨', result.advancing, '#DC2626'], ['平盘', result.flat, '#71717A'], ['下跌', result.declining, '#059669']].flatMap(([label, value, color]) => {
    const current = numberValue(value)
    return current != null ? [{ label: String(label), value: current, color: String(color) }] : []
  })
  const concentration = asRows(result.holdings).filter(row => numberValue(row.weight_pct) != null)
    .sort((left, right) => numberValue(right.weight_pct)! - numberValue(left.weight_pct)!)
    .slice(0, 8).map(row => ({ label: text(row.name ?? row.symbol), value: numberValue(row.weight_pct)!, display: cellText(row.weight_pct, 'weight_pct'), color: colors[0] }))
  const riskRows = asRows(result.holdings).flatMap(row => asRows(row.risk).map(risk => ({
    symbol: row.symbol, name: row.name, ...risk,
    domain: riskDomainLabel(risk.domain as RiskEvidence['domain']) ?? risk.domain,
    ...(risk.fetch_id == null ? { status: '尚未核查', verdict: '尚无核查记录', completeness: null } : {}),
  })))
  const cachedRiskRows = Object.entries(asRecord(result.risk_domains)).map(([domain, evidence]) => ({
    domain: riskDomainLabel(domain as RiskEvidence['domain']) ?? domain, ...asRecord(evidence),
  }))
  const relatedTables = [
    ['已缓存的风险核查', cachedRiskRows], ['近期财务资料', result.financials],
    ['最近成交', result.recent_fills], ['交易日志', result.journal_memories], ['生效中的监控规则', result.active_monitor_rules],
  ] as const
  const tradeChanges = asRecord(comparison.trade_changes)
  const paramChanges = asRows(comparison.parameter_changes)
  const variantMetrics = comparisonMetrics(asRecord(comparison.before_metrics), asRecord(comparison.after_metrics))
  const studyAvailable = Object.keys(eventStudy).length > 0
  const selectedTrade = asRecord(result.selected_trade)
  const selectedConditions = selection?.date ? thresholdByDate.get(selection.date) : undefined
  const assumptions = Array.isArray(backtest.assumptions) ? backtest.assumptions.filter((value): value is string => typeof value === 'string') : []
  const canSelectChart = chartBars.length > 0 || compareLines.length > 0 || equityLines.length > 0
  const hasChart = canSelectChart || minuteLines.length > 0
  const canSelectRange = canSelectChart || (structuredView ? tableRows.some(tableDate) : genericRows.some(dateValue))
  const structuredTable = tableRows.length > 0 && <EvidenceSection title={humanizeStatusText(artifact.title)}
    rows={tableRows} columns={explicitColumns} exportName={`MakeMoney-table-${artifact.id}.csv`}
    onPick={tableRows.some(tableDate) ? date => pointFor(date, '数据表格') : undefined} selected={selection} />
  const rulesBlock = showRules && ( <section className="research-block">
          <h3>规则与参数</h3>
          {Object.values(asRecord(result.assumptions)).some(value => value != null) && <p className="research-muted">已填入可替换的仓位或资金假设。请核对后运行。</p>}
          <RuleEditor key={artifact.id} spec={spec} onRun={onRun} busy={busy} />
          <details><summary>查看完整规则</summary><dl className="research-kv">{Object.entries(spec).map(([key, value]) => <div key={key}><dt>{labels[key] ?? key}</dt><dd>{cellText(value, key)}</dd></div>)}</dl></details>
        </section>)

  return (
    <div className="research-evidence" data-plotted={tab === 'view' && hasChart || undefined} data-structured={structuredView || undefined}>
      <header className="research-evidence-title">
        <span className="research-type"><BookOpenText size={14} />{evidenceLabels[kind] || '研究资料'}</span>
        <h2>{humanizeStatusText(artifact.title)}</h2>
        {(symbol || tradingStart || tradingEnd) && <p className="font-num">{[symbol, [tradingStart, tradingEnd].filter(Boolean).join(' 至 '), meta.frequency ? cellText(meta.frequency) : ''].filter(Boolean).join(' · ')}</p>}
        {summary && (!hasChart || tab !== 'view') && <p>{summary}</p>}
      </header>
      <div className="research-tabs" aria-label="分析内容">
        <button type="button" aria-pressed={tab === 'view'} onClick={() => setTab('view')}><ChartNoAxesCombined size={15} />分析</button>
        <button type="button" aria-pressed={tab === 'data'} onClick={() => setTab('data')}><Table2 size={15} />数据</button>
        <button type="button" aria-pressed={tab === 'sources'} onClick={() => setTab('sources')}><BookOpenText size={15} />来源与口径</button>
      </div>
      {warnings.length > 0 && <div className="research-warnings"><CircleAlert size={16} /><ul>{[...new Set(warnings.map(value => cellText(value)))].map(value => <li key={value}>{value}</li>)}</ul></div>}
      {tab === 'view' && <>
        {metricsCards.length > 0 && <section className="research-block"><h3>核心指标摘要</h3><MetricCardsGrid items={metricsCards} /></section>}
        {structuredView && structuredTable}
        {structuredView && footnotes.length > 0 && <ul className="research-footnotes font-num">{footnotes.map((note, index) => <li key={index}>{note}</li>)}</ul>}
        {kind === 'strategy_draft' && rulesBlock}
        {Object.keys(comparison).length > 0 && (paramChanges.length > 0 || variantMetrics.length > 0) && <section className="research-block">
          <h3>策略版本对比</h3>
          <p className="research-muted">{comparison.snapshot_id ? '两版使用同一冻结行情。' : ''}{comparison.before_run_id && comparison.after_run_id ? ` 运行 ${String(comparison.before_run_id)} → ${String(comparison.after_run_id)}` : ''}</p>
          {!!paramChanges.length && <ResearchTable title="参数变化" rows={paramChanges.map(row => ({ ...row, field: labels[text(row.field)] ?? row.field }))} />}
          {!!variantMetrics.length && <ResearchTable title="两版回测指标" rows={variantMetrics} />}
          {([
            ['共同信号', comparison.common_signals], ['筛除信号与观察收益', comparison.removed_signals], ['新增信号与观察收益', comparison.added_signals],
            ['移除成交', tradeChanges.removed], ['新增成交', tradeChanges.added], ['成交变化', tradeChanges.changed],
          ] as const).map(([title, value]) => {
            const rows = asRows(value)
            return <details key={title}><summary>{title} · {rows.length}</summary><ResearchTable title={title} rows={rows} selected={selection} onPick={rows.some(dateValue) ? date => pointFor(date, '版本对照') : undefined} /></details>
          })}
        </section>}
        {equityLines.length > 0 && <section className="research-block">
          <h3>策略净值与同期基准</h3>
          <ResearchChart dates={equityDates} lines={equityLines} label="策略净值及同期持有基准" selection={selection} onPick={date => pointFor(date, '策略净值')} height={240} />
          {drawdownLines.length > 0 && <details open><summary>回撤曲线</summary><ResearchChart dates={equityDates} lines={drawdownLines} label="策略和基准回撤" selection={selection} onPick={date => pointFor(date, '回撤')} height={165} /></details>}
          {Object.keys(metrics).length > 0 && <ResearchTable title="回测指标" rows={metricRows('指标', metrics)} />}
          {assumptions.length > 0 && <details><summary>成交与费用假设</summary><ul className="research-assumptions">{assumptions.map(value => <li key={value}>{value}</li>)}</ul></details>}
          {(trades.length > 0 || unfilled.length > 0) && <details><summary>成交与未成交记录</summary>
            {trades.length > 0 && <ResearchTable title="逐笔成交" rows={trades} onPick={date => pointFor(date, '成交记录')} selected={selection} />}
            {unfilled.length > 0 && <ResearchTable title="未成交及原因" rows={unfilled} onPick={date => pointFor(date, '未成交记录')} selected={selection} />}
          </details>}
        </section>}
        {Object.keys(selectedTrade).length > 0 && <EvidenceSection title="本轮选中的成交" rows={[selectedTrade]} onPick={date => pointFor(date, '成交记录')} selected={selection} />}
        {minuteLines.length > 0 && <section className="research-block">
          <h3>分时价格与成交量</h3>
          <ResearchChart dates={minutePoints.map(dateValue)} timestamps={minutePoints.map(point => point.timestamp)}
            intradaySpan={spec.span === '5d' ? '5d' : '1d'} lines={minuteLines} label="分时价格、均价和成交量"
            candles={minutePoints.map((row, index) => ({ close: row.price, volume: row.volume,
              open: dateValue(minutePoints[index - 1] ?? {}) === dateValue(row) ? minutePoints[index - 1]?.price : row.price }))}
            baselinePrice={minuteBaseline}
            showCandles={false} showVolume />
        </section>}
        {chartBars.length > 0 && <section className="research-block">
          <div className="research-block-header">
            <h3>价格与成交量</h3>
            <div className="research-control-group">
              <button type="button" aria-pressed={priceStyle === 'candles'} onClick={() => onOptions({ ...options, priceStyle: 'candles' })} title="K 线"><CandlestickChart size={15} />K 线</button>
              <button type="button" aria-pressed={priceStyle === 'line'} onClick={() => onOptions({ ...options, priceStyle: 'line' })} title="收盘价"><LineChart size={15} />收盘</button>
              {maKeys.length > 0 && <button type="button" aria-pressed={showMa} onClick={() => onOptions({ ...options, showMa: !showMa })}>均线</button>}
              <span><select aria-label="图表区间" value={windowSize} onChange={event => onOptions({ ...options, windowSize: Number(event.target.value) })}><option value={0}>全部</option><option value={60}>近 60 根</option><option value={20}>近 20 根</option></select></span>
            </div>
          </div>
          <ResearchChart dates={dates} lines={barLines} candles={chartBars} markers={markers}
            showCandles={priceStyle === 'candles'} showVolume volumeThresholds={volumeThresholds} referenceLines={referenceLines} label="日线、成交量及条件信号图" selection={selection} onPick={pointFor} />
          <p className="research-muted">{[meta.adjustment ? cellText(meta.adjustment) : '', meta.volume_unit ? `成交量单位 ${cellText(meta.volume_unit)}` : '', meta.source ? cellText(meta.source) : ''].filter(Boolean).join(' · ')}</p>
          {markers.length > 0 && <p className="research-muted">棕色圆点为条件信号 · 红色买入 · 绿色卖出。</p>}
          {selectedConditions && selectedConditions.length > 0 && <ResearchTable title={`${selection?.date} 条件数值`} rows={selectedConditions.map(({ label, left, right, hit }) => ({ '条件': label, left, right, hit }))} />}
        </section>}
        {kind === 'kline' && Object.keys(stats).length > 0 && <section className="research-block">
          <h3>核心区间统计</h3>
          <MetricCardsGrid items={klineSummaryCards} />
          <details><summary>展开全部统计字段</summary><ResearchTable title="区间统计"
            rows={metricRows('指标', { ...stats, ...(stats.latest_ma ? { latest_ma: cellText(stats.latest_ma) } : {}) })} /></details>
        </section>}
        {compareLines.length > 0 && <section className="research-block">
          <h3>同起点走势</h3>
          <ResearchChart dates={compareDates} lines={compareLines} label="同起点走势对比" selection={selection} onPick={date => pointFor(date, '同起点走势')} />
          <p className="research-muted">共同首日收盘价为 100；缺少报价的日期留空。</p>
          <ResearchTable title="共同区间涨跌" rows={compareSummary} />
        </section>}
        {specimens.length > 0 && <EvidenceSection title="标的数据覆盖" rows={specimens.map(({ bars: _bars, ...item }) => item)} />}
        {studyAvailable && <section className="research-block">
          <h3>事件后收益分布</h3>
          <ReturnsDistribution observation={observationReturns.length ? observationReturns : rowReturns(observations)} benchmark={benchmarkReturns.length ? benchmarkReturns : rowReturns(reference)} />
          <ResearchTable title="事件研究摘要" rows={metricRows('指标', eventStudy)} />
          {eventStudy.distribution != null && <ResearchTable title="两组完整样本统计" rows={[
            { '组别': '信号样本', ...asRecord(eventStudy.distribution) },
            { '组别': '同期参照', ...asRecord(eventStudy.baseline_distribution) },
          ]} />}
          {asRows(eventStudy.condition_counts).length > 0 && <ResearchTable title="逐条件命中数量" rows={asRows(eventStudy.condition_counts)} />}
        </section>}
        {breadth.length > 0 && <section className="research-block"><h3>市场涨跌家数</h3>
          {breadth.some(row => row.value > 0) ? <BarBreakdown title="上涨、平盘和下跌家数" rows={breadth} /> : <p className="research-muted">暂未取得有效市场采样。</p>}
          {!!result.updated_at && <p className="research-muted">{text(result.updated_at)} · {result.source === 'tencent_core_fallback' ? '腾讯核心样本' : cellText(result.source)}</p>}
          <ResearchTable title="市场家数明细" rows={metricRows('指标', { advancing: result.advancing, flat: result.flat, declining: result.declining, limit_up: result.limit_up, limit_down: result.limit_down })} />
        </section>}
        {sectors.length > 0 && <EvidenceSection title="板块截面" rows={sectors} />}
        {concentration.length > 0 && <section className="research-block"><h3>已知市值集中度</h3>
          <BarBreakdown title="持仓占已知市值的比例" rows={concentration} />
          <p className="research-muted">可估值持仓的合计 {cellText(result.known_market_value)} 元。缺报价的证券见明细。</p>
        </section>}
        {kind === 'events' && genericRows.length > 0 && <section className="research-block"><h3>新闻与公告时间线</h3><EventTimeline rows={genericRows} onPick={date => pointFor(date, '已记录事项')} /></section>}
        <ConceptExample result={result} />
        {comparisonRows.length > 0 && <EvidenceSection title="可比指标" rows={comparisonRows} />}
        {genericRows.length > 0 && kind !== 'events' && !structuredView && <EvidenceSection title={kind === 'portfolio' ? '持仓与估值明细' : '分析明细'} rows={kind === 'portfolio' ? genericRows.map(({ risk: _risk, ...item }) => item) : genericRows} onPick={genericRows.some(dateValue) ? pointFor : undefined} selected={selection} />}
        {riskRows.length > 0 && <EvidenceSection title="持仓风险证据" rows={riskRows} onPick={riskRows.some(dateValue) ? pointFor : undefined} selected={selection} />}
        {relatedTables.map(([title, value]) => {
          const rows = asRows(value)
          return rows.length > 0 && <EvidenceSection key={title} title={title} rows={rows} />
        })}
        <ResearchReview review={asRecord(result.upstream)} />
        {kind !== 'strategy_draft' && rulesBlock}
        {(canSelectRange || structuredView) && <div className="research-context">
          <span className={selection ? 'font-num' : undefined}>{!canSelectRange ? '可基于当前统计视图直接追问' : selectRange ? rangeStart ? '再选择一个交易日作为区间终点' : '先在图表或数据表中选择区间起点' : selection ? [selection.date, selection.start_date, selection.end_date].filter(Boolean).join(' 至 ') : structuredView ? '从数据表选择日期后可追问' : '点击图表日期或从数据表选择行'}</span>
          {canSelectRange && <button type="button" className="research-secondary" aria-pressed={selectRange} onClick={() => { setSelectRange(!selectRange); setRangeStart(undefined) }}><MoveHorizontal size={15} />区间</button>}
          {selection && <button type="button" className="research-secondary" onClick={() => { onSelection(); setRangeStart(undefined); setSelectRange(false) }}>清除</button>}
          <button type="button" className="research-primary" onClick={askSelected} disabled={busy || Boolean(selectRange && rangeStart)}>{structuredView ? '根据本表追问' : selection ? '问这段' : '根据本图追问'}<ArrowUpRight size={15} /></button>
        </div>}
      </>}
      {summary && hasChart && tab === 'view' && <p className="research-muted">{summary}</p>}
      {tab === 'data' && <>
        {structuredTable}
        {minutePoints.length > 0 && <EvidenceSection title={`分时行情 · ${minutePoints.length} 行`}
          rows={minutePoints.map(({ timestamp: _timestamp, time, ...point }) => ({ ...point, '分钟': time }))} />}
        {bars.length > 0 && <EvidenceSection title={`原始行情 · ${bars.length} 行`} rows={bars} onPick={pointFor} selected={selection} />}
        {conditionRows.length > 0 && <EvidenceSection title="逐日条件明细" rows={conditionRows} onPick={pointFor} selected={selection} />}
        {signalRows.length > 0 && <EvidenceSection title="命中信号" rows={signalRows} onPick={pointFor} selected={selection} />}
        {observations.length > 0 && <EvidenceSection title="事件后收益样本" rows={observations} onPick={pointFor} selected={selection} />}
        {reference.length > 0 && <EvidenceSection title="参照收益样本" rows={reference} onPick={pointFor} selected={selection} />}
        {trades.length > 0 && <EvidenceSection title="逐笔成交" rows={trades} onPick={pointFor} selected={selection} />}
        {unfilled.length > 0 && <EvidenceSection title="未成交及原因" rows={unfilled} onPick={pointFor} selected={selection} />}
        {equity.length > 0 && <EvidenceSection title="逐日净值、基准与回撤" rows={equity} onPick={pointFor} selected={selection} />}
        {compareRows.length > 0 && <EvidenceSection title="比较原始日期与数值" rows={compareRows} onPick={pointFor} selected={selection} />}
        {genericRows.length > 0 && <EvidenceSection title="分析明细" rows={genericRows} onPick={genericRows.some(dateValue) ? pointFor : undefined} selected={selection} />}
        <section className="research-block"><h3><Braces size={16} />原始工件</h3>
          <details><summary>查看数据字段</summary><pre className="research-json">{humanizeStatusText(JSON.stringify(payload, null, 2))}</pre></details>
          <button type="button" className="research-secondary" onClick={() => {
            const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' }))
            const download = document.createElement('a')
            download.href = url
            download.download = `MakeMoney-research-${artifact.id}.json`
            download.click()
            setTimeout(() => URL.revokeObjectURL(url), 0)
          }}><ArrowDownToLine size={15} />下载数据</button>
        </section>
        {specimens.length > 0 && specimens.filter(specimen => asRows(specimen.bars).length > 0).map(specimen => <EvidenceSection key={text(specimen.symbol)} title={`${text(specimen.name ?? specimen.symbol)}实际行情`} rows={asRows(specimen.bars)} onPick={pointFor} selected={selection} />)}
        {(selection || canSelectChart) && <div className="research-context"><span>{selectRange ? rangeStart ? '再选区间终点' : '请选择区间起点' : selection ? [selection.date, selection.start_date, selection.end_date].filter(Boolean).join(' 至 ') : '选一行可带入追问'}</span>
          <button type="button" className="research-secondary" aria-pressed={selectRange} onClick={() => { setSelectRange(!selectRange); setRangeStart(undefined) }}><MoveHorizontal size={15} />区间</button>
          {!!selection && <button type="button" className="research-primary" disabled={busy || Boolean(selectRange && rangeStart)} onClick={askSelected}>问这段<ArrowUpRight size={15} /></button>}
        </div>}
      </>}
      {tab === 'sources' && <>
        <section className="research-block"><h3>数据来源</h3>
          {sources.length > 0 ? <ul className="research-source-list">{sources.map((source, index) => {
            const record = asRecord(source)
            const href = text(record.url ?? record.href)
            return <li key={index}>{/^https?:\/\//.test(href) ? <a href={href} target="_blank" rel="noreferrer">{text(record.name ?? record.title) || href}<ArrowUpRight size={14} /></a> : cellText(source)}</li>
          })}</ul> : <p className="research-muted">本轮未附外部数据源。</p>}
        </section>
        <section className="research-block"><h3>区间与口径</h3>
          <dl className="research-kv">{Object.entries(meta).filter(([key]) => key !== 'source' && key !== 'sources').map(([key, value]) => <div key={key}><dt>{labels[key] ?? key}</dt><dd>{cellText(value, key)}</dd></div>)}
            {result.updated_at != null && <div><dt>更新时间</dt><dd>{cellText(result.updated_at)}</dd></div>}
            {result.run_id != null && <div><dt>运行编号</dt><dd>{cellText(result.run_id)}</dd></div>}
            {result.version != null && <div><dt>格式版本</dt><dd>{cellText(result.version)}</dd></div>}
            <div><dt>工件</dt><dd>#{artifact.id} · {new Date(artifact.created_at).toLocaleString('zh-CN')}</dd></div>
          </dl>
        </section>
        <ResearchReview review={asRecord(result.upstream)} />
      </>}
      {!hasChart && tab === 'view' && !genericRows.length && !metricsCards.length && !tableRows.length && !klineSummaryCards.length && !summary && !warnings.length && !showRules && <p className="research-muted research-no-data">本轮暂无可绘制的时间序列。完整依据可在数据和来源中查看。</p>}
    </div>
  )
}
