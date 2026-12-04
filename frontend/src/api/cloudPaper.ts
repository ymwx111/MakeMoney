import type { AccountSummary, LiveQuoteTick, PositionItem, RiskCheckItem } from './client'

export interface PaperTrade {
  symbol: string
  name?: string
  side: 'BUY' | 'SELL'
  price: number
  quantity: number
  rationale?: string
}

interface PaperPosition extends PositionItem {
  bought_today: number
}

export interface PaperOrder {
  id: number
  trade_date: string
  symbol: string
  name: string
  side: PaperTrade['side']
  fill_price: number
  quantity: number
  amount: number
  commission: number
  stamp_duty: number
  transfer_fee: number
  note: string
}

export interface PaperLedger {
  initial: number
  cash: number
  realized: number
  positions: PaperPosition[]
  orders: PaperOrder[]
}

export interface PaperRiskSettings {
  max_single_position_pct: number
  max_total_position_pct: number
  min_cash_reserve_pct: number
  max_daily_drawdown_pct: number
  block_st_stocks: boolean
}

export function newPaperLedger(initial = 500_000): PaperLedger {
  return { initial, cash: initial, realized: 0, positions: [], orders: [] }
}

const money = (value: number) => Math.round(value * 100) / 100

export function paperSummary(paper: PaperLedger, date: string, quotes: Record<string, LiveQuoteTick> = {}): AccountSummary {
  const positions = paper.positions.map(position => {
    const { bought_today, ...row } = position
    const last_price = quotes[row.symbol]?.price ?? row.last_price
    const market_value = money(last_price * row.quantity)
    const unrealized_pnl = money(market_value - row.avg_cost * row.quantity)
    return { ...row, last_price, market_value, unrealized_pnl,
      available_quantity: row.quantity - (row.last_buy_date === date ? bought_today : 0),
      unrealized_pnl_pct: row.avg_cost ? (last_price / row.avg_cost - 1) * 100 : 0,
    }
  })
  const market_value = money(positions.reduce((total, row) => total + row.market_value, 0))
  const total_equity = money(paper.cash + market_value)
  const total_pnl = money(total_equity - paper.initial)
  return { account_name: '模拟账户', broker_mode: 'PAPER', initial_capital: paper.initial, cash: paper.cash,
    market_value, total_equity, total_pnl, total_pnl_pct: total_pnl / paper.initial * 100, realized_pnl: paper.realized,
    position_ratio_pct: total_equity > 0 ? market_value / total_equity * 100 : 0, positions }
}

export function checkPaperTrade(paper: PaperLedger, settings: PaperRiskSettings, trade: PaperTrade, date: string,
  quotes: Record<string, LiveQuoteTick>) {
  const { symbol, side, price, quantity } = trade
  const quote = quotes[symbol]
  const buy = side === 'BUY'
  const account = paperSummary(paper, date, quotes)
  const position = account.positions.find(row => row.symbol === symbol)
  const name = quote?.name || position?.name || trade.name || symbol
  const amount = money(price * quantity)
  const commission = money(Math.max(5, amount * 0.00025))
  const stamp_duty = buy ? 0 : money(amount * 0.0005)
  const transfer_fee = money(amount * 0.00001)
  const fees = commission + stamp_duty + transfer_fee
  const cashAfter = money(paper.cash - (buy ? amount + fees : fees - amount))
  const checks: RiskCheckItem[] = []
  const check = (rule: string, pass: boolean, detail: string) => {
    checks.push({ rule, status: pass ? 'PASS' : 'BLOCK', detail: pass ? '通过' : detail })
  }
  check('委托参数', (side === 'BUY' || side === 'SELL') && Number.isSafeInteger(quantity) && quantity > 0
    && price > 0 && Number.isSafeInteger(Math.round(price * 100)) && Math.abs(price - money(price)) < 0.000001, '请输入有效价格和股数。')
  const minimum = symbol.startsWith('68') ? 200 : 100
  const singleShareIncrement = /^(?:68|4|8|92)/.test(symbol)
  check('A 股最小申报数量', (!buy && quantity === position?.available_quantity)
    || (quantity >= minimum && (singleShareIncrement || quantity % 100 === 0)), '交易数量不符合该板块申报单位。')
  if (!buy) check('T+1 可卖数量', quantity <= (position?.available_quantity ?? 0), '当日买入的 A 股不可当日卖出，或可卖股数不足。')
  check('行情', Boolean(quote?.price && quote.prev_close), '缺少可核验的行情，暂缓模拟成交。')
  if (quote?.prev_close) {
    const st = /^(?:S\*?ST|\*?ST)/i.test(name)
    const limit = /^(?:4|8|92)/.test(symbol) ? 0.30 : /^(?:30|68)/.test(symbol) ? 0.20 : st ? 0.05 : 0.10
    const upper = money(quote.prev_close * (1 + limit))
    const lower = money(quote.prev_close * (1 - limit))
    check('涨跌停限制', price >= lower && price <= upper && (buy ? quote.price < upper : quote.price > lower),
      '委托价格超出涨跌停区间，或行情处于不可撮合一侧。')
  }
  if (buy) {
    check('风险股', !settings.block_st_stocks || !/^(?:S\*?ST|\*?ST)|退市|退$/.test(name.toUpperCase()), '风险设置禁止买入 ST 或退市风险股。')
    const mark = quote?.price ?? price
    const marketAfter = account.market_value + mark * quantity
    const equityAfter = cashAfter + marketAfter
    check('资金余量', cashAfter >= 0 && cashAfter >= equityAfter * settings.min_cash_reserve_pct, '可用现金不足或低于预留比例。')
    check('单股仓位', equityAfter > 0 && (position?.market_value ?? 0) + mark * quantity <= equityAfter * settings.max_single_position_pct, '超过单股仓位上限。')
    check('总仓位', equityAfter > 0 && marketAfter <= equityAfter * settings.max_total_position_pct, '超过账户总仓位上限。')
    const dayOrders = paper.orders.filter(order => order.trade_date === date)
    const quantityAtOpen = new Map(account.positions.map(row => [row.symbol, row.quantity]))
    let startCash = paper.cash
    for (const order of dayOrders) {
      const wasBuy = order.side === 'BUY'
      startCash += (wasBuy ? order.amount : -order.amount) + order.commission + order.stamp_duty + order.transfer_fee
      quantityAtOpen.set(order.symbol, (quantityAtOpen.get(order.symbol) ?? 0) + (wasBuy ? -order.quantity : order.quantity))
    }
    let startEquity = startCash
    let hasOpeningMarks = true
    for (const [code, shares] of quantityAtOpen) {
      if (!shares) continue
      const previousClose = quotes[code]?.prev_close
      if (!previousClose) hasOpeningMarks = false
      else startEquity += previousClose * shares
    }
    if (settings.max_daily_drawdown_pct > 0) check('单日回撤', hasOpeningMarks && startEquity > 0
      && (startEquity - equityAfter) / startEquity <= settings.max_daily_drawdown_pct, '超过单日回撤上限或缺少昨收数据。')
  }
  const risk_passed = checks.every(row => row.status !== 'BLOCK')
  const risk_level: RiskCheckItem['status'] = risk_passed ? 'PASS' : 'BLOCK'
  return { risk: { risk_passed, risk_level, checks }, name, amount, commission, stamp_duty, transfer_fee, fees,
    cashAfter, lastPrice: quote?.price ?? price }
}

export function fillPaperTrade(paper: PaperLedger, trade: PaperTrade, checked: ReturnType<typeof checkPaperTrade>, date: string, id: number) {
  const { symbol, side, price, quantity, rationale } = trade
  const { name, amount, commission, stamp_duty, transfer_fee, fees, cashAfter, lastPrice } = checked
  const existing = paper.positions.find(row => row.symbol === symbol)
  const previousShares = existing?.quantity ?? 0
  const buy = side === 'BUY'
  const shares = previousShares + (buy ? quantity : -quantity)
  paper.cash = cashAfter
  paper.positions = paper.positions.filter(row => row.symbol !== symbol)
  if (!buy && existing) paper.realized = money(paper.realized + amount - fees - quantity * existing.avg_cost)
  if (shares > 0) {
    const avg_cost = buy ? ((existing?.avg_cost ?? 0) * previousShares + amount + fees) / shares : existing!.avg_cost
    const market_value = money(lastPrice * shares)
    paper.positions.push({
      id: existing?.id ?? id, symbol, name, quantity: shares, avg_cost,
      bought_today: (existing?.last_buy_date === date ? existing.bought_today : 0) + (buy ? quantity : 0),
      last_buy_date: buy ? date : existing!.last_buy_date, last_price: lastPrice,
      available_quantity: 0, market_value, unrealized_pnl: 0, unrealized_pnl_pct: 0,
    })
  }
  paper.orders.unshift({ id, trade_date: date, symbol, name, side, fill_price: price, quantity, amount,
    commission, stamp_duty, transfer_fee, note: rationale ?? '' })
  return id
}
