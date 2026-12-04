import { parseBacktestInput, runBacktestResearch } from './backtest.ts'
import { ApiError, asText, dayCount, isRecord, record, round } from './http.ts'
import { ALLOWED_INDEX_SPECS, fetchDailyBarsAndStats, fetchIndexIntraday, fetchLiveQuotes, fetchMarketOverview,
  fetchStockIntraday, intradaySpan, lookupStocks, mean, normalizeSymbol } from './market.ts'

type CanvasKind = 'kline' | 'intraday' | 'compare' | 'market' | 'strategy' | 'table' | 'metrics'
type Evidence = { kind: CanvasKind; title: string; result: Record<string, unknown> }
type ToolOutput = { data: unknown; evidence?: Evidence }
const string = { type: 'string' }
const integer = { type: 'integer' }
const number = { type: 'number' }
const range = { days: integer, recent_bars: integer }
const symbols = { type: 'array', items: string }

function defineTool(name: string, description: string, properties: Record<string, unknown> = {}, required: string[] = []) {
  return { type: 'function', function: { name, description, parameters: { type: 'object', properties, required, additionalProperties: false } } }
}

export const CLOUD_TOOLS = [
  defineTool('lookup_stock', '用证券代码、名称或拼音首字母查找 A 股。', { q: string }, ['q']),
  defineTool('get_live_quote', '查询 A 股最新价格和涨跌。', { symbol: string, symbols }),
  defineTool('get_daily_bars_and_stats', '读取前复权日 K、技术指标和区间统计，并展示图表。', { symbol: string, ...range }, ['symbol']),
  defineTool('get_intraday_chart', '展示个股或指数的 1 日、5 日分时。指数必须使用带交易所前缀的 index_code。',
    { symbol: string, index_code: string, span: { type: 'string', enum: ['1d', '5d'] } }),
  defineTool('compare_stocks', '在共同交易日期内，以首日 100 为基准比较 2 至 5 只股票。', { symbols, ...range }, ['symbols']),
  defineTool('get_market_overview', '读取 A 股核心指数、两市成交额及腾讯核心样本行情热度。'),
  defineTool('run_strategy_backtest', '使用前复权日线回测内置策略并展示净值与成交。', {
    symbol: string, strategy_id: { type: 'string', enum: ['dual_ma', 'rsi_mean_reversion', 'volume_breakout'] },
    days: integer, initial_capital: number, params: { type: 'object' },
  }, ['symbol', 'strategy_id']),
  defineTool('get_portfolio_and_journal', '读取本轮由浏览器提供的持仓、现金、关注列表及交易日志。'),
  defineTool('present_canvas_view', '在画布展示已有证据支持的表格或指标卡片。', {
    kind: { type: 'string', enum: ['table', 'metrics'] }, title: string, subtitle: string,
    columns: { type: 'array', items: string }, rows: { type: 'array', items: { type: 'object' } },
    metrics: { type: 'array', items: { type: 'object', properties: { label: string, value: { type: ['string', 'number'] },
      note: string, tone: { type: 'string', enum: ['neutral', 'up', 'down', 'accent'] } }, required: ['label', 'value'] } },
    notes: { type: 'array', items: string },
  }, ['kind', 'title']),
]

function evidence(kind: CanvasKind, title: string, result: Record<string, unknown>, data: unknown): ToolOutput {
  return { data, evidence: { kind, title, result } }
}

function normalizedSymbols(value: unknown): string[] {
  return Array.isArray(value) ? [...new Set(value.map(normalizeSymbol))] : []
}

async function compareStocks(symbols: string[], days: number, signal: AbortSignal) {
  if (symbols.length < 2 || symbols.length > 5) throw new ApiError(400, '请选择 2 至 5 只不同的股票。')
  const studies = await Promise.all(symbols.map(symbol => fetchDailyBarsAndStats(symbol, days, signal)))
  const datesByStock = studies.map(study => new Set(study.bars.map(bar => bar.date)))
  const common = new Set([...datesByStock[0]].filter(date => datesByStock.every(dates => dates.has(date))))
  const actual_start = [...common][0] ?? null, actual_end = [...common].at(-1) ?? null
  const series = studies.map(study => {
    const bars = study.bars.filter(bar => common.has(bar.date))
    return { symbol: study.symbol, name: study.name,
      values: bars.map(bar => ({ date: bar.date, value: round(bar.close / bars[0].close * 100) })) }
  })
  const comparison_rows = studies.map(study => {
    const bars = study.bars.filter(bar => common.has(bar.date))
    const first = bars[0]?.close ?? null, last = bars.at(-1)?.close ?? null
    return { symbol: study.symbol, name: study.name, actual_start, actual_end, first_close: first, last_close: last,
      mean_close: bars.length ? round(mean(bars.map(bar => bar.close))) : null,
      return_pct: first !== null && last !== null ? round((last / first - 1) * 100, 2) : null,
      high: bars.length ? Math.max(...bars.map(bar => bar.high)) : null,
      low: bars.length ? Math.min(...bars.map(bar => bar.low)) : null }
  })
  const missing = common.size ? [] : ['共同有效交易日期']
  const metadata = { source: studies[0].metadata.source, adjustment: 'qfq', actual_start, actual_end, bar_count: common.size }
  const result = { series, comparison_rows, metadata, missing }
  return evidence('compare', 'A 股走势对比', result, { comparison_rows, metadata, missing })
}

function presentCanvasView(args: Record<string, unknown>) {
  const kind = args.kind
  const title = asText(args.title).trim().slice(0, 128)
  if (!title || (kind !== 'table' && kind !== 'metrics')) throw new ApiError(400, '请选择有效的画布类型和标题。')
  const columns = Array.isArray(args.columns) ? [...new Set(args.columns.map(asText).filter(Boolean))].slice(0, 16) : []
  const rows = Array.isArray(args.rows) ? args.rows.filter(isRecord).slice(0, 80) : []
  const metrics = Array.isArray(args.metrics) ? args.metrics.map(record).filter(item => asText(item.label)
    && (typeof item.value === 'number' || typeof item.value === 'string')).slice(0, 16) : []
  const footnotes = (Array.isArray(args.notes) ? args.notes : [args.notes]).map(asText).filter(Boolean).slice(0, 12)
  const subtitle = asText(args.subtitle).slice(0, 300)
  if (kind === 'table' ? !rows.length : !metrics.length) throw new ApiError(400, '画布缺少可展示的数据。')
  const result = { title, subtitle, summary: subtitle, columns: columns.length ? columns : undefined, rows,
    metrics_cards: metrics, footnotes }
  return evidence(kind, title, result, { kind, title, rows: rows.length, metrics: metrics.length })
}

export async function runCanvasTool(tool: string, args: Record<string, unknown>, portfolio: unknown, signal: AbortSignal): Promise<ToolOutput> {
  switch (tool) {
    case 'lookup_stock':
      return { data: await lookupStocks(asText(args.q), signal) }
    case 'get_live_quote': {
      const symbols = normalizedSymbols(args.symbols ?? [args.symbol])
      if (!symbols.length || symbols.length > 40) throw new ApiError(400, '请提供 1 至 40 只股票。')
      return { data: { quotes: await fetchLiveQuotes(symbols, signal) } }
    }
    case 'get_daily_bars_and_stats': {
      const result = await fetchDailyBarsAndStats(normalizeSymbol(args.symbol), dayCount(args.recent_bars ?? args.days, 60), signal)
      const { metadata, stats, indicators, quote, missing, bars } = result
      return evidence('kline', `${result.name} · 日 K 与成交量`, result,
        { metadata, stats, indicators, quote, missing, recent_bars_tail: bars.slice(-5) })
    }
    case 'get_intraday_chart': {
      const span = intradaySpan(args.span)
      const ticker = asText(args.symbol).trim().toLowerCase()
      const index = asText(args.index_code) || (Object.hasOwn(ALLOWED_INDEX_SPECS, ticker) ? ticker : '')
      const chart = index ? await fetchIndexIntraday(index, span, signal) : await fetchStockIntraday(normalizeSymbol(ticker), span, signal)
      const label = chart.quote?.name || ('name' in chart ? asText(chart.name) : '') || chart.symbol
      const metadata = { source: chart.source, symbol: chart.symbol, name: label,
        actual_start: chart.points[0]?.date ?? null, actual_end: chart.points.at(-1)?.date ?? null }
      const missing = chart.points.length ? [] : ['可用分时行情']
      return evidence('intraday', `${label} · ${span === '1d' ? '当日' : '五日'}分时`,
        { intraday: chart, metadata, spec: { span }, missing },
        { metadata, span, quote: chart.quote, point_count: chart.points.length, last: chart.points.at(-1), missing })
    }
    case 'compare_stocks':
      return compareStocks(normalizedSymbols(args.symbols), dayCount(args.recent_bars ?? args.days, 60), signal)
    case 'get_market_overview': {
      const overview = await fetchMarketOverview(true, signal)
      return evidence('market', 'A 股市场概览', { ...overview, ...overview.radar, summary_rows: overview.indices }, overview)
    }
    case 'run_strategy_backtest': {
      const { bars, metadata, backtest } = await runBacktestResearch(parseBacktestInput(args), signal)
      const { trades, equity_curve, ...metrics } = backtest
      const equity = equity_curve.map(point => ({ ...point,
        equity: round(backtest.initial_capital * (1 + point.strategy_pct / 100), 2),
        benchmark_equity: round(backtest.initial_capital * (1 + point.benchmark_pct / 100), 2) }))
      const assumptions = ['信号在收盘后确认，下一交易日开盘撮合。买入按 100 股整手，当日买入的股份次日可卖。',
        '佣金按成交额的 0.025% 计，最低 5 元。卖出另计 0.05% 印花税。',
        '开盘跳过止损或止盈价格时按开盘价成交。同日触及两个阈值时优先计止损。区间末持仓以收盘价估值。']
      return evidence('strategy', `${backtest.stock_name} · ${backtest.strategy_name}`,
        { bars, metadata, backtest: { ...backtest, metrics, equity_curve: equity, assumptions } }, { ...metrics, recent_trades: trades.slice(-5), metadata })
    }
    case 'get_portfolio_and_journal': {
      const context = record(portfolio)
      return { data: Object.keys(context).length ? context : { missing: ['本轮未提供持仓与日志'] } }
    }
    case 'present_canvas_view':
      return presentCanvasView(args)
    default:
      throw new ApiError(400, '工具不可用。')
  }
}
