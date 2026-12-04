import { ApiError, dayCount, numberOrNull, numericId, record, round } from './http.ts'
import { type DailyBar, fetchDailyBarsAndStats, mean, normalizeSymbol, priceLimit, rsiSeries } from './market.ts'

export const STRATEGY_TEMPLATES = [
  {
    id: 'dual_ma', name: '双均线趋势跟踪', category: '趋势跟踪',
    description: '短期均线上穿长期均线买入，下穿卖出，并设止损和止盈。',
    default_params: { fast_window: 5, slow_window: 20, stop_loss_pct: 0.08, take_profit_pct: 0.25 },
  },
  {
    id: 'rsi_mean_reversion', name: 'RSI 超卖反弹', category: '均值回归',
    description: 'RSI14 自超卖区回升时买入，达到超买阈值时卖出，并设止损和止盈。',
    default_params: { rsi_buy: 30, rsi_sell: 70, stop_loss_pct: 0.08, take_profit_pct: 0.20 },
  },
  {
    id: 'volume_breakout', name: '放量突破 20 日高点', category: '动量突破',
    description: '放量收盘突破此前 20 个交易日最高价时买入，按止损或止盈离场。',
    default_params: { vol_ratio_min: 1.5, stop_loss_pct: 0.08, take_profit_pct: 0.25 },
  },
] as const

type StrategyId = typeof STRATEGY_TEMPLATES[number]['id']
export interface BacktestInput {
  symbol: string
  strategy_id: StrategyId
  days?: number
  initial_capital?: number
  params?: Record<string, number>
}

export function parseBacktestInput(input: unknown): BacktestInput {
  const body = record(input)
  const symbol = normalizeSymbol(body.symbol)
  const template = STRATEGY_TEMPLATES.find(item => item.id === body.strategy_id)
  if (!template) throw new ApiError(400, '请选择有效的策略模板。')
  const capital = body.initial_capital == null ? 100_000 : numberOrNull(body.initial_capital)
  if (capital === null || capital <= 0 || capital > Number.MAX_SAFE_INTEGER / 100) throw new ApiError(400, '初始本金无效。')
  const supplied = record(body.params)
  const params: Record<string, number> = { ...template.default_params }
  for (const [key, fallback] of Object.entries(params)) {
    const value = supplied[key] === undefined ? fallback : numberOrNull(supplied[key])
    if (value === null || value <= 0) throw new ApiError(400, '策略参数超出有效范围。')
    params[key] = value
  }
  if (params.stop_loss_pct >= 1 || params.take_profit_pct > 10
    || (template.id === 'dual_ma' && (!Number.isInteger(params.fast_window) || !Number.isInteger(params.slow_window)
      || params.fast_window >= params.slow_window || params.slow_window > 600))
    || (template.id === 'rsi_mean_reversion' && (params.rsi_buy >= params.rsi_sell || params.rsi_sell > 100))) {
    throw new ApiError(400, '策略参数超出有效范围。')
  }
  return { symbol, strategy_id: template.id, days: Math.max(60, dayCount(body.days, 120)), initial_capital: capital, params }
}

function signalsFor(bars: DailyBar[], strategy: StrategyId, params: Record<string, number>) {
  const closes = bars.map(bar => bar.close)
  const rsi = strategy === 'rsi_mean_reversion' ? rsiSeries(closes) : []
  const average = (end: number, window: number) => mean(closes.slice(end - window, end))
  return bars.map((bar, i) => {
    if (strategy === 'dual_ma' && i >= params.slow_window) {
      const previous = average(i, params.fast_window) - average(i, params.slow_window)
      const current = average(i + 1, params.fast_window) - average(i + 1, params.slow_window)
      if (previous <= 0 && current > 0) return { buy: '均线金叉' }
      if (previous >= 0 && current < 0) return { sell: '均线死叉' }
    } else if (strategy === 'rsi_mean_reversion') {
      const previous = rsi[i - 1], current = rsi[i]
      if (previous != null && current != null && previous <= params.rsi_buy && current > params.rsi_buy) return { buy: 'RSI 超卖反弹' }
      if (current != null && current >= params.rsi_sell) return { sell: 'RSI 达到超买阈值' }
    } else if (strategy === 'volume_breakout' && i >= 20) {
      const priorHigh = Math.max(...bars.slice(i - 20, i).map(item => item.high))
      const priorVolume = mean(bars.slice(i - 5, i).map(item => item.volume))
      if (bar.close > priorHigh && priorVolume > 0 && bar.volume >= priorVolume * params.vol_ratio_min) return { buy: '放量突破 20 日高点' }
    }
    return {}
  })
}

interface BacktestTrade {
  date: string
  side: 'BUY' | 'SELL'
  price: number
  quantity: number
  amount: number
  fee: number
  pnl: number | null
  pnl_pct: number | null
  reason: string
}

export function simulateBacktest(bars: DailyBar[], input: BacktestInput, stockName = input.symbol) {
  const request = parseBacktestInput(input)
  const { symbol, strategy_id, initial_capital: capital = 100_000, params = {} } = request
  const template = STRATEGY_TEMPLATES.find(item => item.id === strategy_id)!
  if (bars.length < 2) throw new ApiError(400, '历史 K 线数据不足。')
  const signals = signalsFor(bars, strategy_id, params)
  const limit = priceLimit(symbol, stockName)
  const commission = (amount: number) => Math.max(5, amount * 0.00025)
  let cash = capital, shares = 0, entryPrice = 0, entryCost = 0, entryDate = ''
  let peak = capital, benchmarkPeak = 1, drawdown = 0, lastEquity = capital
  const dailyReturns: number[] = [], pnlByTrade: number[] = []
  const trades: BacktestTrade[] = []
  const equity_curve = bars.map((bar, i) => {
    const previous = bars[i - 1]
    const signal = signals[i - 1]
    if (previous && bar.volume > 0) {
      const locked = bar.high === bar.low
      const limitUp = locked && bar.open >= previous.close * (1 + limit - 0.002)
      const limitDown = locked && bar.open <= previous.close * (1 - limit + 0.002)
      if (shares > 0 && entryDate < bar.date && !limitDown) {
        const stop = round(entryPrice * (1 - params.stop_loss_pct), 2)
        const take = round(entryPrice * (1 + params.take_profit_pct), 2)
        let price = bar.open, reason = signal.sell
        // Fill opening gaps at the open. If both intraday thresholds are touched, take the stop first.
        if (bar.open <= stop) reason = '触发止损'
        else if (bar.open >= take) reason = '触发止盈'
        else if (!reason && bar.low <= stop) { price = stop; reason = '触发止损' }
        else if (!reason && bar.high >= take) { price = take; reason = '触发止盈' }
        if (reason) {
          const amount = shares * price
          const fee = commission(amount) + amount * 0.0005
          const pnl = amount - fee - entryCost
          cash += amount - fee
          pnlByTrade.push(pnl)
          trades.push({ date: bar.date, side: 'SELL', price, quantity: shares, amount: round(amount, 2), fee: round(fee, 2),
            pnl: round(pnl, 2), pnl_pct: round(pnl / entryCost * 100, 2), reason })
          shares = 0
        }
      } else if (!shares && signal.buy && !limitUp) {
        const lotValue = bar.open * 100
        const lots = Math.floor(Math.min(cash - 5, cash / 1.00025) / lotValue)
        if (lots > 0) {
          shares = lots * 100
          entryPrice = bar.open
          entryDate = bar.date
          const amount = shares * entryPrice
          const fee = commission(amount)
          entryCost = amount + fee
          cash -= entryCost
          trades.push({ date: bar.date, side: 'BUY', price: entryPrice, quantity: shares,
            amount: round(amount, 2), fee: round(fee, 2), pnl: null, pnl_pct: null, reason: signal.buy })
        }
      }
    }
    const equity = cash + shares * bar.close
    const benchmark = bar.close / bars[0].close
    peak = Math.max(peak, equity)
    benchmarkPeak = Math.max(benchmarkPeak, benchmark)
    const drawdown_pct = (1 - equity / peak) * 100
    drawdown = Math.max(drawdown, drawdown_pct)
    if (i) dailyReturns.push(equity / lastEquity - 1)
    lastEquity = equity
    const return_pct = round((equity / capital - 1) * 100)
    return { date: bar.date, equity: round(equity, 2), return_pct, strategy_pct: return_pct, benchmark_pct: round((benchmark - 1) * 100),
      drawdown_pct: round(drawdown_pct), benchmark_drawdown_pct: round((1 - benchmark / benchmarkPeak) * 100) }
  })
  const meanReturn = mean(dailyReturns)
  const deviation = Math.sqrt(mean(dailyReturns.map(value => (value - meanReturn) ** 2)))
  const wins = pnlByTrade.filter(value => value > 0), losses = pnlByTrade.filter(value => value < 0)
  return {
    symbol, stock_name: stockName, strategy_id, strategy_name: template.name, params, initial_capital: capital,
    start_date: bars[0].date, end_date: bars[bars.length - 1].date, equity_curve, trades,
    total_return_pct: round((lastEquity / capital - 1) * 100, 2),
    annual_return_pct: round(((lastEquity / capital) ** (252 / dailyReturns.length) - 1) * 100, 2),
    benchmark_return_pct: round(equity_curve[equity_curve.length - 1].benchmark_pct, 2),
    max_drawdown_pct: round(drawdown, 2), sharpe_ratio: deviation ? round(meanReturn / deviation * Math.sqrt(252), 2) : 0,
    win_rate_pct: pnlByTrade.length ? round(wins.length / pnlByTrade.length * 100, 2) : 0,
    profit_loss_ratio: wins.length && losses.length ? round(mean(wins) / -mean(losses), 2) : 0,
    trade_count: pnlByTrade.length, total_trades: pnlByTrade.length, ai_diagnosis: '',
  }
}

export async function runBacktestResearch(input: BacktestInput, signal?: AbortSignal) {
  const study = await fetchDailyBarsAndStats(input.symbol, Math.min(Math.max(input.days ?? 120, 60), 600), signal)
  const bars = study.bars.filter(bar => !bar.is_intraday)
  const result = simulateBacktest(bars, input, study.name)
  const backtest = { id: numericId(), ...result, created_at: new Date().toISOString() }
  return { bars, backtest, metadata: {
    ...study.metadata, has_intraday_bar: false, intraday_as_of: undefined, intraday_source: undefined,
    bar_count: bars.length, actual_start: backtest.start_date, actual_end: backtest.end_date,
  } }
}

export async function runBacktest(input: unknown, signal?: AbortSignal) {
  return (await runBacktestResearch(parseBacktestInput(input), signal)).backtest
}
