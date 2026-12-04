import { ApiError, asText, dayCount, numberOrNull as num, record, round } from './http.ts'

const SOURCE = '腾讯行情'
const TENCENT_APP = 'https://web.ifzq.gtimg.cn/appstock/app'
const TENCENT_PROXY_APP = 'https://proxy.finance.qq.com/ifzqgtimg/appstock/app'
const BROWSER_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'

export const MAJOR_INDEX_SPECS = {
  sh000001: '上证指数', sz399001: '深证成指', sz399006: '创业板指', sh000688: '科创50',
} as const
export const ALLOWED_INDEX_SPECS = { ...MAJOR_INDEX_SPECS, sh000300: '沪深300' } as const

export const POPULAR_ASHARES = [
  ['600519', '贵州茅台', '白酒'], ['300750', '宁德时代', '电池'], ['000858', '五粮液', '白酒'],
  ['601318', '中国平安', '保险'], ['600036', '招商银行', '银行'], ['002594', '比亚迪', '汽车整车'],
  ['600900', '长江电力', '电力'], ['000333', '美的集团', '白色家电'], ['601899', '紫金矿业', '工业金属'],
  ['688981', '中芯国际', '半导体'], ['300059', '东方财富', '证券'], ['600276', '恒瑞医药', '化学制药'],
  ['601012', '隆基绿能', '光伏设备'], ['002475', '立讯精密', '消费电子'], ['600309', '万华化学', '化学制品'],
  ['000001', '平安银行', '银行'], ['601138', '工业富联', '通信设备'], ['002230', '科大讯飞', '软件开发'],
  ['688111', '金山办公', '软件开发'], ['300308', '中际旭创', '通信设备'], ['600030', '中信证券', '证券'],
  ['601888', '中国中免', '旅游零售'], ['000725', '京东方A', '光学光电子'], ['600887', '伊利股份', '饮料乳品'],
  ['002415', '海康威视', '计算机设备'], ['601919', '中远海控', '航运港口'], ['600585', '海螺水泥', '水泥'],
  ['300760', '迈瑞医疗', '医疗器械'], ['603288', '海天味业', '调味发酵品'], ['002371', '北方华创', '半导体'],
].map(([symbol, name, industry]) => ({ symbol, name, industry }))

export function getShanghaiNow(now = new Date()) {
  const clock = new Date(now.getTime() + 8 * 60 * 60 * 1000)
  return { date: clock.toISOString().slice(0, 10), weekday: clock.getUTCDay(), minute: clock.getUTCHours() * 60 + clock.getUTCMinutes() }
}

export function getMarketSessionStatus(now = new Date()) {
  const { weekday, minute } = getShanghaiNow(now)
  if (weekday === 0 || weekday === 6) return { status: 'CLOSED', label: '周末休市' }
  if (minute < 555) return { status: 'PRE_MARKET', label: 'A股盘前' }
  if (minute < 570) return { status: 'AUCTION', label: '集合竞价' }
  if (minute < 690 || (minute >= 780 && minute < 900)) return { status: 'TRADING', label: 'A股交易中' }
  if (minute < 780) return { status: 'MIDDAY_BREAK', label: '午间休市' }
  return { status: 'POST_MARKET', label: 'A股盘后' }
}

export function normalizeSymbol(raw: unknown): string {
  const match = /^(?:(?:SH|SZ|BJ)\.?)?(\d{1,6})(?:\.(?:SH|SZ|BJ))?$/i.exec(asText(raw).trim())
  if (!match) throw new ApiError(400, '请输入有效的 A 股代码。')
  return match[1].padStart(6, '0')
}

export function toTencentCode(raw: string): string {
  const symbol = normalizeSymbol(raw)
  const prefix = /^(?:4|8|92)/.test(symbol) ? 'bj' : /^[69]/.test(symbol) ? 'sh' : 'sz'
  return `${prefix}${symbol}`
}

export function exchangeAndBoard(symbol: string) {
  const code = toTencentCode(symbol)
  if (code.startsWith('bj')) return { exchange: '北交所', board: '北交所' }
  if (code.startsWith('sh')) return { exchange: '上交所', board: code.startsWith('sh68') ? '科创板' : '主板' }
  return { exchange: '深交所', board: code.startsWith('sz30') ? '创业板' : '主板' }
}

export function priceLimit(symbol: string, name: string): number {
  if (/^(?:4|8|92)/.test(symbol)) return 0.30
  if (/^(?:30|68)/.test(symbol)) return 0.20
  return /^(?:S\*?ST|\*?ST)/i.test(name) ? 0.05 : 0.10
}

async function tencentFetch(url: string, signal?: AbortSignal) {
  const timeout = AbortSignal.timeout(8000)
  try {
    const response = await fetch(url, {
      redirect: 'manual', signal: signal ? AbortSignal.any([timeout, signal]) : timeout,
      headers: { Referer: 'https://gu.qq.com/', 'User-Agent': BROWSER_UA },
    })
    if (response.ok) return response
  } catch {
    // Use a stable, user-facing error for transport failures.
  }
  throw new ApiError(502, '暂时无法获取腾讯行情。')
}

function ymd(value: unknown) {
  const match = /^(\d{4})-?(\d{2})-?(\d{2})$/.exec(asText(value))
  if (!match) return null
  const date = `${match[1]}-${match[2]}-${match[3]}`
  const at = new Date(`${date}T00:00:00Z`)
  return Number.isFinite(at.getTime()) && at.toISOString().startsWith(date) ? date : null
}

function parseQuote(fields: unknown[], symbol: string, now: Date) {
  const price = num(fields[3])
  const at = /^(\d{8})(\d{2})(\d{2})(\d{2})$/.exec(asText(fields[30]))
  if (fields.length < 38 || fields[2] !== symbol || price === null || price <= 0 || !at) return null
  const date = ymd(at[1])
  const as_of = `${date}T${at[2]}:${at[3]}:${at[4]}+08:00`
  if (!date || Number(at[2]) > 23 || Number(at[3]) > 59 || Number(at[4]) > 59) return null
  const [, lotsInTrade, amountInTrade] = asText(fields[35]).split('/')
  const lots = num(fields[36]) ?? num(lotsInTrade)
  const amountWan = num(fields[37])
  const is_trading_time = date === getShanghaiNow(now).date && Number(at[2]) * 60 + Number(at[3]) >= 570
    && getMarketSessionStatus(now).status === 'TRADING'
  return {
    tick: {
      symbol, name: asText(fields[1]), price, prev_close: num(fields[4]), open: num(fields[5]),
      high: num(fields[33]), low: num(fields[34]), volume: lots !== null && lots >= 0 ? Math.trunc(lots * 100) : null,
      amount: num(amountInTrade) ?? (amountWan === null ? null : amountWan * 10_000), change: num(fields[31]),
      change_pct: num(fields[32]), date, as_of, is_trading_time, source: SOURCE,
    },
    turnover_rate: num(fields[38]), pe_ttm: num(fields[39]), mv_billion: num(fields[45]), pb: num(fields[46]),
  }
}

type TencentQuote = NonNullable<ReturnType<typeof parseQuote>>
export type LiveQuoteTick = TencentQuote['tick']

export function parseTencentQuotes(text: string, now = new Date()): Map<string, TencentQuote> {
  const result = new Map<string, TencentQuote>()
  for (const [, code, value] of text.matchAll(/v_((?:sh|sz|bj)\d{6})="([^"\r\n]*)"/g)) {
    const quote = parseQuote(value.split('~'), code.slice(2), now)
    if (quote) result.set(code, quote)
  }
  return result
}

async function fetchQuotes(codes: string[], signal?: AbortSignal): Promise<Map<string, TencentQuote>> {
  const result = new Map<string, TencentQuote>()
  const unique = [...new Set(codes)]
  for (let i = 0; i < unique.length; i += 40) {
    const chunk = unique.slice(i, i + 40)
    const response = await tencentFetch(`https://qt.gtimg.cn/q=${chunk.join(',')}`, signal)
    const received = parseTencentQuotes(new TextDecoder('gb18030').decode(await response.arrayBuffer()))
    for (const code of chunk) {
      const quote = received.get(code)
      if (quote) result.set(code, quote)
    }
  }
  return result
}

export async function fetchLiveQuotes(symbols: string[], signal?: AbortSignal): Promise<Record<string, LiveQuoteTick>> {
  const quotes = await fetchQuotes(symbols.map(toTencentCode), signal)
  return Object.fromEntries([...quotes.values()].map(({ tick }) => [tick.symbol, tick]))
}

const majorCodes = Object.keys(MAJOR_INDEX_SPECS)
const radarCodes = [...majorCodes, ...POPULAR_ASHARES.map(({ symbol }) => toTencentCode(symbol))]

function indexQuotes(quotes: Map<string, TencentQuote>) {
  return Object.entries(MAJOR_INDEX_SPECS).flatMap(([code, name]) => {
    const tick = quotes.get(code)?.tick
    return tick ? [{ ...tick, code, name: tick.name || name }] : []
  })
}

export type MarketOverviewIndex = ReturnType<typeof indexQuotes>[number]

export async function fetchLiveIndexQuotes(signal?: AbortSignal): Promise<MarketOverviewIndex[]> {
  return indexQuotes(await fetchQuotes(majorCodes, signal))
}

function marketRadar(quotes: Map<string, TencentQuote>) {
  let advancing = 0, declining = 0, flat = 0, limit_up = 0, limit_down = 0
  const sectors = new Map<string, { name: string; pct: number }[]>()
  for (const { symbol, name, industry } of POPULAR_ASHARES) {
    const tick = quotes.get(toTencentCode(symbol))?.tick
    if (!tick || tick.change_pct === null) continue
    const pct = tick.change_pct
    if (pct > 0) advancing++
    else if (pct < 0) declining++
    else flat++
    const ratio = priceLimit(symbol, tick.name || name)
    if (tick.prev_close && tick.prev_close > 0) {
      const cents = Math.round(tick.prev_close * 100)
      if (pct > 0 && Math.round(tick.price * 100) === Math.round(cents * (1 + ratio))) limit_up++
      if (pct < 0 && Math.round(tick.price * 100) === Math.round(cents * (1 - ratio))) limit_down++
    } else {
      if (Math.abs(pct - ratio * 100) < 0.05) limit_up++
      if (Math.abs(pct + ratio * 100) < 0.05) limit_down++
    }
    const group = sectors.get(industry) ?? []
    group.push({ name: tick.name || name, pct })
    sectors.set(industry, group)
  }
  const indices = indexQuotes(quotes).flatMap(({ change_pct }) => change_pct === null ? [] : [change_pct])
  const total = advancing + declining + flat
  const positive = indices.filter(pct => pct > 0).length
  const unchanged = indices.filter(pct => pct === 0).length
  const score = Math.round(total ? 100 * (advancing + flat / 2) / total
    : indices.length ? 100 * (positive + unchanged / 2) / indices.length : 50)
  const ranked = [...sectors].map(([name, members]) => {
    const leader = members.reduce((best, item) => item.pct > best.pct ? item : best)
    return { name, change_pct: round(mean(members.map(member => member.pct)), 2), leader: leader.name, leader_pct: leader.pct }
  }).sort((a, b) => a.change_pct - b.change_pct)
  const labels = ['冰点谨慎', '偏弱震荡', '中性平衡', '偏暖活跃', '情绪高潮']
  return {
    source: 'tencent_core_fallback', updated_at: new Date().toISOString(), sentiment_score: score,
    sentiment_label: labels[Math.min(4, Math.floor(score / 20))], advancing, declining, flat, limit_up, limit_down,
    top_sectors: ranked.slice(-8).reverse(), bottom_sectors: ranked.slice(0, 8),
  }
}

export type MarketRadar = ReturnType<typeof marketRadar>

export async function fetchMarketRadar(signal?: AbortSignal): Promise<MarketRadar> {
  return marketRadar(await fetchQuotes(radarCodes, signal))
}

export async function fetchMarketOverview(includeRadar: boolean, signal?: AbortSignal) {
  const quotes = await fetchQuotes(includeRadar ? radarCodes : majorCodes, signal)
  const indices = indexQuotes(quotes)
  const sh = quotes.get('sh000001')?.tick.amount ?? 0
  const sz = quotes.get('sz399001')?.tick.amount ?? 0
  return {
    session: getMarketSessionStatus(), indices, total_turnover_yuan: sh > 0 && sz > 0 ? round(sh + sz, 2) : null,
    as_of: indices.map(item => item.as_of).sort().at(-1) ?? null, source: indices[0]?.source ?? null,
    radar: includeRadar ? marketRadar(quotes) : null,
  }
}

export type MarketOverviewResponse = Awaited<ReturnType<typeof fetchMarketOverview>>
export type IntradaySpan = '1d' | '5d'

export function intradaySpan(value: unknown): IntradaySpan {
  if (value === '5d') return '5d'
  if (value == null || value === '1d') return '1d'
  throw new ApiError(400, 'span 必须为 1d 或 5d。')
}

export function parseIntradayDay(block: unknown, prevClose: number | null, useTurnoverVwap: boolean) {
  const { date: rawDate, data } = record(block)
  const date = ymd(rawDate)
  if (!date || !Array.isArray(data)) return []
  let previousVolume = 0
  let priceSum = 0
  let count = 0
  const points = new Map<number, {
    timestamp: number; date: string; time: string; price: number; avg_price: number;
    avg_price_basis: 'sample_mean' | 'turnover'; volume: number; change_pct: number | null;
  }>()
  const midnight = Date.parse(`${date}T00:00:00Z`) / 1000
  for (const line of data) {
    const [clock, rawPrice, rawVolume, rawAmount] = asText(line).trim().split(/\s+/)
    if (!/^(?:09[3-5]\d|1[0-4][0-5]\d|1500)$/.test(clock)) continue
    const price = num(rawPrice), cumulative = num(rawVolume), amount = num(rawAmount)
    if (price === null || price <= 0 || cumulative === null || cumulative < 0) continue
    const time = `${clock.slice(0, 2)}:${clock.slice(2)}`
    // The chart uses UTC labels for the Shanghai market clock.
    const timestamp = midnight + Number(clock.slice(0, 2)) * 3600 + Number(clock.slice(2)) * 60
    if (points.has(timestamp)) continue
    const volume = Math.max(0, Math.trunc(cumulative) - previousVolume)
    previousVolume = Math.trunc(cumulative)
    priceSum += price
    count++
    const candidate = useTurnoverVwap && amount !== null && cumulative > 0
      ? [amount / (cumulative * 100), amount / cumulative].find(vwap => vwap >= price * 0.5 && vwap <= price * 2)
      : undefined
    points.set(timestamp, {
      timestamp, date, time, price, avg_price: candidate ?? priceSum / count,
      avg_price_basis: candidate === undefined ? 'sample_mean' : 'turnover', volume,
      change_pct: prevClose !== null && prevClose > 0 ? (price / prevClose - 1) * 100 : null,
    })
  }
  return [...points.values()].sort((a, b) => a.timestamp - b.timestamp)
}

export function parseTencentIntraday(payload: unknown, code: string, span: IntradaySpan, useTurnoverVwap: boolean, now = new Date()) {
  const symbol = code.slice(2)
  const stock = record(record(record(payload).data)[code])
  const fields = record(stock.qt)[code]
  const tick = Array.isArray(fields) ? parseQuote(fields, symbol, now)?.tick : undefined
  const blocks = (span === '1d' ? [stock.data] : Array.isArray(stock.data) ? stock.data : [])
    .map(record).sort((a, b) => asText(a.date).localeCompare(asText(b.date)))
  let prevClose: number | null = null
  const points = blocks.flatMap(block => {
    const baseline: number | null = tick && tick.date === ymd(block.date) ? tick.prev_close ?? prevClose : prevClose
    const parsed = parseIntradayDay(block, baseline, useTurnoverVwap)
    prevClose = parsed.at(-1)?.price ?? prevClose
    return parsed
  })
  return { symbol, span, points, quote: tick ? { ...tick, is_live: tick.is_trading_time } : null, source: SOURCE }
}

async function readTencentJson(response: Response): Promise<unknown> {
  const body = (await response.text()).trim().replace(/^(?:var\s+)?[\w$]+\s*=\s*/, '').replace(/;$/, '')
  return JSON.parse(body)
}

async function fetchIntraday(code: string, span: IntradaySpan, useTurnoverVwap: boolean, signal?: AbortSignal) {
  const endpoint = span === '1d' ? 'minute' : 'day'
  async function load(base: string) {
    const response = await tencentFetch(`${base}/${endpoint}/query?code=${code}`, signal)
    return parseTencentIntraday(await readTencentJson(response), code, span, useTurnoverVwap)
  }
  try {
    const intraday = await load(TENCENT_APP)
    if (intraday.points.length) return intraday
  } catch {
    // Retry failed requests and malformed responses on the proxy.
  }
  signal?.throwIfAborted()
  return load(TENCENT_PROXY_APP)
}

export function fetchStockIntraday(symbol: string, span: IntradaySpan = '1d', signal?: AbortSignal) {
  return fetchIntraday(toTencentCode(symbol), span, true, signal)
}

export async function fetchIndexIntraday(raw: string, span: IntradaySpan = '1d', signal?: AbortSignal) {
  const code = raw.trim().toLowerCase()
  if (!Object.hasOwn(ALLOWED_INDEX_SPECS, code)) throw new ApiError(404, 'Not found')
  const name = ALLOWED_INDEX_SPECS[code as keyof typeof ALLOWED_INDEX_SPECS]
  const intraday = await fetchIntraday(code, span, false, signal)
  return { ...intraday, code, name: intraday.quote?.name || name }
}

export function parseSmartbox(text: string) {
  const value = /\bv_hint="([^"\r\n]*)"/.exec(text)?.[1]
  if (value === undefined) throw new ApiError(502, '股票搜索数据格式无效。')
  return value.split('^').flatMap(entry => {
    const [exchange, symbol, name, , type] = entry.split('~')
    if (!/^(sh|sz|bj)$/.test(exchange) || !/^\d{6}$/.test(symbol) || !name || type !== 'GP-A') return []
    return [{ symbol, name: name.replace(/\\u([\da-f]{4})/gi, (_, code: string) => String.fromCharCode(parseInt(code, 16))) }]
  })
}

export async function lookupStocks(query: string, signal?: AbortSignal) {
  const q = query.trim().toLowerCase().slice(0, 80)
  const local = POPULAR_ASHARES.filter(stock => stock.symbol.includes(q) || stock.name.toLowerCase().includes(q))
    .map(({ symbol, name }) => ({ symbol, name }))
  if (!q) return { items: local.slice(0, 12), partial: false }
  let live: typeof local = []
  let partial = false
  try {
    const response = await tencentFetch(`https://smartbox.gtimg.cn/s3/?v=2&t=gp&c=1&q=${encodeURIComponent(q)}`, signal)
    live = parseSmartbox(new TextDecoder('gb18030').decode(await response.arrayBuffer()))
  } catch {
    partial = true
  }
  const items = [...new Map([...live, ...local.filter(item => !live.some(other => other.symbol === item.symbol))]
    .map(item => [item.symbol, item])).values()].slice(0, 20)
  return { items, partial }
}

async function fetchCompanyProfile(symbol: string, tencentCode: string, signal?: AbortSignal) {
  const timeout = AbortSignal.timeout(2500)
  const secid = `${tencentCode.startsWith('sh') ? 1 : 0}.${symbol}`
  try {
    const response = await fetch(`https://push2.eastmoney.com/api/qt/stock/get?secid=${secid}&fltt=2&invt=2&fields=f57,f58,f127,f189`, {
      redirect: 'manual', signal: signal ? AbortSignal.any([timeout, signal]) : timeout,
      headers: { Referer: 'https://quote.eastmoney.com/', 'User-Agent': BROWSER_UA },
    })
    if (!response.ok) return null
    const data = record(record(await response.json()).data)
    const name = asText(data.f58).trim(), industry = asText(data.f127).trim()
    if (data.f57 !== symbol || !name) return null
    return { name, industry: industry && !/^-+$/.test(industry) ? industry : null,
      listing_date: ymd(String(data.f189 ?? '')), profile_checked_at: new Date().toISOString() }
  } catch {
    return null
  }
}

export async function fetchQuickStockProfile(raw: string, signal?: AbortSignal) {
  const symbol = normalizeSymbol(raw)
  const code = toTencentCode(symbol)
  const local = POPULAR_ASHARES.find(item => item.symbol === symbol)
  const [quotes, company] = await Promise.allSettled([fetchQuotes([code], signal), fetchCompanyProfile(symbol, code, signal)])
  signal?.throwIfAborted()
  const live = quotes.status === 'fulfilled' ? quotes.value.get(code) : undefined
  const profile = company.status === 'fulfilled' ? company.value : null
  if (!live && !local && !profile) {
    if (quotes.status === 'rejected') throw quotes.reason
    throw new ApiError(404, '未找到该股票。')
  }
  const tick = live?.tick
  return {
    symbol, name: profile?.name || tick?.name || local?.name || symbol, ...exchangeAndBoard(symbol),
    industry: profile?.industry ?? local?.industry ?? null, listing_date: profile?.listing_date ?? null,
    profile_checked_at: profile?.profile_checked_at ?? null,
    profile_source: profile ? '东方财富' : local ? '本地证券目录' : '腾讯行情证券名称',
    quote_source: live ? SOURCE : null, quote_cached: false,
    quote: live && tick ? {
      price: tick.price, previous_close: tick.prev_close, open: tick.open, high: tick.high, low: tick.low,
      change_pct: tick.change_pct, amount: tick.amount, as_of: tick.as_of, turnover_rate: live.turnover_rate,
      pe_ttm: live.pe_ttm, pb: live.pb, mv_billion: live.mv_billion,
    } : null,
  }
}

export type QuickStockProfileData = Awaited<ReturnType<typeof fetchQuickStockProfile>>

export interface DailyBar {
  date: string
  open: number
  high: number
  low: number
  close: number
  volume: number
}

export function parseTencentDailyBars(rows: unknown): DailyBar[] {
  const result = new Map<string, DailyBar>()
  if (!Array.isArray(rows)) return []
  for (const row of rows) {
    if (!Array.isArray(row) || row.length < 6) continue
    const date = ymd(row[0])
    const [open, close, high, low, lots] = row.slice(1, 6).map(num)
    if (!date || open === null || close === null || high === null || low === null || lots === null
      || low <= 0 || lots < 0 || high < Math.max(open, close) || low > Math.min(open, close)) continue
    result.set(date, { date, open, close, high, low, volume: Math.round(lots * 100) })
  }
  return [...result.values()].sort((a, b) => a.date.localeCompare(b.date))
}

export function mean(values: number[]): number {
  return values.reduce((sum, value) => sum + value, 0) / values.length
}

export function rsiSeries(closes: number[]): (number | null)[] {
  let gain = 0, loss = 0
  return closes.map((close, index) => {
    if (!index) return null
    const delta = close - closes[index - 1]
    const up = Math.max(delta, 0), down = Math.max(-delta, 0)
    gain = index <= 14 ? gain + up / 14 : (gain * 13 + up) / 14
    loss = index <= 14 ? loss + down / 14 : (loss * 13 + down) / 14
    if (index < 14) return null
    return loss === 0 ? (gain > 0 ? 100 : 50) : 100 - 100 / (1 + gain / loss)
  })
}

function dailyStats(bars: ReturnType<typeof enrichBars>, volume_unit: string) {
  const first = bars[0], last = bars.at(-1)
  let peak = first, maxDrawdown = 0, peakDate: string | null = null, troughDate: string | null = null
  let high = first, low = first, totalVolume = 0, value = 0
  for (const bar of bars) {
    if (bar.close >= peak.close) peak = bar
    const decline = (1 - bar.close / peak.close) * 100
    if (decline > maxDrawdown) {
      maxDrawdown = decline
      peakDate = peak.date
      troughDate = bar.date
    }
    if (bar.high > high.high) high = bar
    if (bar.low < low.low) low = bar
    value += bar.close * bar.volume
    totalVolume += bar.volume
  }
  const sorted = bars.map(bar => bar.close).sort((a, b) => a - b)
  const middle = Math.floor(sorted.length / 2)
  return {
    bar_count: bars.length, actual_start: first?.date ?? null, actual_end: last?.date ?? null, volume_unit,
    period_change_pct: last ? round((last.close / first.close - 1) * 100) : null,
    first_open: first?.open ?? null, first_close: first?.close ?? null, last_close: last?.close ?? null,
    mean_close: last ? round(mean(sorted)) : null,
    median_close: last ? round((sorted[middle] + sorted[Math.floor((sorted.length - 1) / 2)]) / 2) : null,
    vwap: totalVolume ? round(value / totalVolume) : null,
    period_high: high?.high ?? null, period_high_date: high?.date ?? null,
    period_low: low?.low ?? null, period_low_date: low?.date ?? null,
    max_drawdown_pct: last ? round(maxDrawdown) : null,
    max_drawdown_peak_date: peakDate, max_drawdown_trough_date: troughDate,
    avg_volume: last ? totalVolume / bars.length : null, total_volume: last ? totalVolume : null,
    latest_ma: { ma5: last?.ma5 ?? null, ma20: last?.ma20 ?? null, ma60: last?.ma60 ?? null },
  }
}

function enrichBars(bars: DailyBar[], intradayDate: string | null) {
  const prefix = [0]
  return bars.map((bar, i) => {
    prefix.push(prefix[i] + bar.close)
    const movingAverage = (window: number) => i + 1 >= window ? round((prefix[i + 1] - prefix[i + 1 - window]) / window) : null
    return {
      ...bar, ma5: movingAverage(5), ma20: movingAverage(20), ma60: movingAverage(60),
      pct_chg: i > 0 ? round((bar.close / bars[i - 1].close - 1) * 100) : null,
      is_intraday: bar.date === intradayDate,
    }
  })
}

function dailyIndicators(bars: ReturnType<typeof enrichBars>, turnover: number | null) {
  const last = bars.at(-1)
  const recent = bars.slice(-20)
  const previousVolumes = bars.slice(-6, -1).map(bar => bar.volume)
  const avgVolume = previousVolumes.length === 5 ? mean(previousVolumes) : 0
  let ema12 = bars[0]?.close ?? 0, ema26 = ema12, dif = 0, dea = 0, previousHistogram = 0
  for (const bar of bars) {
    previousHistogram = dif - dea
    ema12 += (bar.close - ema12) * 2 / 13
    ema26 += (bar.close - ema26) * 2 / 27
    dif = ema12 - ema26
    dea += (dif - dea) * 2 / 10
  }
  const histogram = dif - dea
  const macd_signal = !last ? null : previousHistogram <= 0 && histogram > 0 ? '金叉'
    : previousHistogram >= 0 && histogram < 0 ? '死叉' : histogram > 0 ? '多头区间' : histogram < 0 ? '空头区间' : '中性'
  const rsi = rsiSeries(bars.map(bar => bar.close)).at(-1)
  let trend = '区间整理'
  if (last?.ma5 != null && last.ma20 != null) {
    if (last.ma60 !== null && last.close > last.ma5 && last.ma5 > last.ma20 && last.ma20 > last.ma60) trend = '强势多头排列'
    else if (last.ma60 !== null && last.close < last.ma5 && last.ma5 < last.ma20 && last.ma20 < last.ma60) trend = '空头下跌趋势'
    else if (last.close > last.ma20) trend = '震荡偏多'
    else if (last.close < last.ma20) trend = '弱势震荡'
  }
  return {
    close: last?.close ?? null, pct_chg: last?.pct_chg ?? null, trend, macd_signal,
    macd_dif: last ? round(dif) : null, macd_dea: last ? round(dea) : null, macd_hist: last ? round(2 * histogram) : null,
    rsi14: rsi == null ? null : round(rsi, 2), vol_ratio5: last && avgVolume > 0 ? round(last.volume / avgVolume, 2) : null,
    turnover, support_20d: recent.length ? Math.min(...recent.map(bar => bar.low)) : null,
    resistance_20d: recent.length ? Math.max(...recent.map(bar => bar.high)) : null,
  }
}

export async function fetchDailyBarsAndStats(raw: string, days: number, signal?: AbortSignal) {
  const symbol = normalizeSymbol(raw)
  const code = toTencentCode(symbol)
  const count = dayCount(days, 60)
  async function loadRows(endpoint: string) {
    const response = await tencentFetch(`${endpoint}?param=${code},day,,,${count + 60},qfq`, signal)
    const payload = record(await readTencentJson(response))
    if (payload.code !== 0) throw new ApiError(502, '腾讯日线行情暂不可用。')
    const stock = record(record(payload.data)[code])
    return parseTencentDailyBars(stock.qfqday ?? stock.day)
  }
  async function dailyRows() {
    try {
      const rows = await loadRows(`${TENCENT_APP}/fqkline/get`)
      if (rows.length) return rows
    } catch {
      signal?.throwIfAborted()
    }
    return loadRows(`${TENCENT_PROXY_APP}/newfqkline/get`)
  }
  const [rows, quoteDetails] = await Promise.all([
    dailyRows(),
    fetchQuotes([code], signal).then(quotes => quotes.get(code)).catch(() => undefined),
  ])
  const quote = quoteDetails?.tick
  const hasIntradayBar = Boolean(quote?.is_trading_time && rows.at(-1)?.date === quote.date)
  const all = enrichBars(rows, hasIntradayBar && quote ? quote.date : null)
  const bars = all.slice(-count)
  const volume_unit = 'shares'
  const stats = dailyStats(bars, volume_unit)
  const name = quote?.name || POPULAR_ASHARES.find(item => item.symbol === symbol)?.name || symbol
  const asOf = new Date().toISOString()
  const metadata = {
    symbol, name, source: SOURCE, actual_start: stats.actual_start, actual_end: stats.actual_end, as_of: asOf,
    adjustment: 'qfq', volume_unit, bar_count: bars.length, stale: !bars.length, has_intraday_bar: hasIntradayBar,
    ...(hasIntradayBar && quote ? { intraday_as_of: quote.as_of, intraday_source: quote.source } : {}),
  }
  return { symbol, name, bars, metadata, stats, indicators: dailyIndicators(all, quoteDetails?.turnover_rate ?? null),
    quote, valuation: { pe_ttm: quoteDetails?.pe_ttm ?? null, pb: quoteDetails?.pb ?? null, mv_billion: quoteDetails?.mv_billion ?? null },
    missing: bars.length ? [] : ['可用日 K 数据'] }
}

export async function fetchQuickStockChart(symbol: string, days: number, signal?: AbortSignal) {
  const { symbol: code, bars, metadata, quote, missing } = await fetchDailyBarsAndStats(symbol, days, signal)
  return { symbol: code, bars, metadata, quote, missing }
}

export async function fetchStockOverview(symbol: string, days: number, signal?: AbortSignal) {
  const data = await fetchDailyBarsAndStats(symbol, days, signal)
  const kline = data.bars.map(({ date, volume, open, high, low, close, ma5, ma20, ma60 }) => ({
    time: date, volume, open, high, low, close, ma5: ma5 ?? 0, ma20: ma20 ?? 0, ma60: ma60 ?? 0,
  }))
  return {
    symbol: data.symbol, name: data.name, in_watchlist: false, indicators: data.indicators, kline, news: [], reports: [],
    spot: { ...data.quote, ...data.valuation, symbol: data.symbol, name: data.name, price: data.quote?.price ?? data.indicators.close,
      change_pct: data.quote?.change_pct ?? data.indicators.pct_chg,
      turnover_rate: data.indicators.turnover },
  }
}
