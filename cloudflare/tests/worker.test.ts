import assert from 'node:assert/strict'
import { test } from 'node:test'
import worker from '../src/index.ts'
import { simulateBacktest } from '../src/backtest.ts'
import { validateLlmBaseUrl } from '../src/llm.ts'
import { fetchIndexIntraday, fetchMarketOverview, fetchDailyBarsAndStats, fetchQuickStockProfile, parseSmartbox,
  parseTencentDailyBars, parseTencentIntraday, toTencentCode } from '../src/market.ts'

const env = { ASSETS: { fetch: () => new Response('SPA asset') } }
const ctx = {}
const call = (path: string, input?: unknown) => worker.fetch(new Request(`https://worker.example.com${path}`, input === undefined
  ? undefined : { method: 'POST', body: JSON.stringify(input) }), env, ctx)

function quoteLine(code: string, price: number, amount: number) {
  const fields = Array<string>(47).fill('')
  fields[1] = code
  fields[2] = code.slice(2)
  fields[3] = String(price)
  fields[4] = String(price - 1)
  fields[30] = '20261204100000'
  fields[31] = '1'
  fields[32] = '0.05'
  fields[35] = `${price}/123/${amount}`
  fields[36] = '123'
  fields[38] = '2'
  return `v_${code}="${fields.join('~')}";`
}

const indexDay = { date: '20261204', data: ['0930 3673 100 186000', '0931 3677 200 372000'] }
const tencentRows = Array.from({ length: 75 }, (_, index) => {
  const date = new Date(Date.UTC(2026, 0, index + 1)).toISOString().slice(0, 10)
  const price = 32 + index / 10
  return [date, price, price + 0.3, price + 0.5, price - 0.5, 100 + index]
})

function tencentResponse(url: URL): Response {
  if (url.hostname === 'qt.gtimg.cn') {
    const codes = url.pathname.slice(3).split(',')
    return new Response(codes.map(code => quoteLine(code, code === 'sh000001' ? 3675 : 50, 123_456.78)).join('\n'))
  }
  if (url.pathname.includes('/fqkline/')) {
    const code = url.searchParams.get('param')!.split(',')[0]
    return Response.json({ code: 0, data: { [code]: { qfqday: tencentRows } } })
  }
  if (url.pathname.includes('/minute/') || url.pathname.includes('/day/')) {
    const code = url.searchParams.get('code')!
    const data = url.pathname.includes('/day/') ? [indexDay] : indexDay
    return Response.json({ code: 0, data: { [code]: { data } } })
  }
  if (url.hostname === 'smartbox.gtimg.cn') return new Response(String.raw`v_hint="sh~600519~\u8305\u53f0~mt~GP-A"`)
  throw new Error('Unexpected fixture route')
}

function dnsReply(url: URL) {
  return url.searchParams.get('type') === '1' ? Response.json({ Status: 0, Answer: [{ type: 1, data: '1.1.1.1' }] })
    : Response.json({ Status: 0 })
}

function frames(text: string) {
  return text.trim().split('\n\n').map(frame => {
    const [event, data] = frame.split('\n')
    return { event: event.slice(7), data: JSON.parse(data.slice(6)) }
  })
}

test('LLM URL validation rejects internal names, non-HTTPS, credentials and non-public IPs', () => {
  const blocked = [
    'http://api.deepseek.com/v1', 'https://localhost/v1', 'https://127.0.0.1/v1',
    'https://169.254.169.254/latest', 'https://10.0.0.5/v1', 'https://192.168.1.1/v1',
    'https://[::1]/v1', 'https://user:pass@api.openai.com/v1', 'https://dev.local./v1',
    'https://service.internal/v1', 'https://dev.localhost/v1', 'https://172.31.2.4/',
    'https://2130706433/v1', 'https://0x7f000001/v1', 'https://100.127.255.255/',
    'https://0.0.0.2/', 'https://224.0.0.1/', 'https://192.0.2.5/', 'https://[fe80::1]/',
    'https://[fc00::1]/', 'https://[::ffff:127.0.0.1]/', 'https://api.deepseek.com/v1?redirect=https://localhost',
  ]
  for (const url of blocked) assert.throws(() => validateLlmBaseUrl(url), { status: 400 })
  for (const url of ['https://api.deepseek.com/v1', 'https://dashscope.aliyuncs.com/compatible-mode/v1']) {
    assert.equal(validateLlmBaseUrl(`${url}///`).href, url)
  }
})

test('Tencent QFQ bar mapping uses close before high and volume in shares', () => {
  const bars = parseTencentDailyBars([['2026-12-04', '12.00', '12.10', '13.00', '11.00', '1234']])
  assert.deepEqual(bars, [{ date: '2026-12-04', open: 12, close: 12.1, high: 13, low: 11, volume: 123_400 }])
})

test('index minute parser uses running sample mean even when turnover appears plausible', () => {
  const payload = { code: 0, data: { sh000001: { data: indexDay } } }
  const chart = parseTencentIntraday(payload, 'sh000001', '1d', false)
  assert.equal(chart.points[1].avg_price, 3675)
  assert.equal(chart.points[1].avg_price_basis, 'sample_mean')
  assert.equal(chart.points[1].volume, 100)
  const stock = parseTencentIntraday(payload, 'sh000001', '1d', true)
  assert.equal(stock.points[1].avg_price, 1860)
  assert.equal(stock.points[1].avg_price_basis, 'turnover')
  assert.equal(toTencentCode('000001'), 'sz000001')
})

test('Smartbox decoding accepts only the specified A-share listings', () => {
  const rows = parseSmartbox(String.raw`v_hint="sh~600519~\u8d35\u5dde\u8305\u53f0~gzmt~GP-A^bj~920002~\u4e2d~z~GP-A^hk~000001~Ignored~g~GP-A^sz~399001~Ignored~i~ZS"`)
  assert.deepEqual(rows, [{ symbol: '600519', name: '贵州茅台' }, { symbol: '920002', name: '中' }])
})

test('backtest uses next-session signals, T+1, board lots, minimum fees and sell stamp duty', () => {
  const bars = [10, 9, 11, 10, 9.5].map((close, i) => ({
    date: `2026-12-0${i + 1}`, open: close, high: close + 0.2, low: i === 3 ? 8 : i === 4 ? 8.9 : close - 0.2,
    close, volume: 100_000,
  }))
  const input = { symbol: '000001', strategy_id: 'dual_ma' as const, initial_capital: 2500,
    params: { fast_window: 1, slow_window: 2 } }
  const result = simulateBacktest(bars, input)
  assert.deepEqual(result, simulateBacktest(bars, input))
  assert.equal(result.trades.length, 2)
  assert.deepEqual(result.trades.map(({ date, side, quantity, fee }) => ({ date, side, quantity, fee })), [
    { date: '2026-12-04', side: 'BUY', quantity: 200, fee: 5 },
    { date: '2026-12-05', side: 'SELL', quantity: 200, fee: 5.95 },
  ])
  assert.equal(result.trade_count, 1)
  assert.equal(result.equity_curve.length, bars.length)
  for (const point of result.equity_curve) {
    assert.ok(Number.isFinite(point.equity))
    assert.ok(Number.isFinite(point.return_pct))
    assert.equal(point.return_pct, point.strategy_pct)
  }
  assert.equal(result.trades[1].pnl, -110.95)
})

test('market overview sums both positive exchange turnovers and indices bypass stock normalization', async t => {
  const codes: string[] = []
  let missingShenzhen = false
  t.mock.method(globalThis, 'fetch', async (input: string | URL) => {
    const url = new URL(input)
    codes.push(url.searchParams.get('code') ?? url.pathname)
    if (missingShenzhen && url.hostname === 'qt.gtimg.cn') {
      return new Response(quoteLine('sh000001', 3675, 123_456.78))
    }
    return tencentResponse(url)
  })
  const overview = await fetchMarketOverview(true)
  assert.equal(codes.length, 1)
  assert.equal(codes[0].slice(3).split(',').length, 34)
  assert.equal(overview.total_turnover_yuan, 246_913.56)
  assert.equal(overview.radar?.source, 'tencent_core_fallback')
  assert.equal((await fetchIndexIntraday('sh000001', '5d')).points[1].avg_price, 3675)
  assert.equal(codes[1], 'sh000001')
  missingShenzhen = true
  assert.equal((await fetchMarketOverview(false)).total_turnover_yuan, null)
})

test('index intraday retries a 501 on the Tencent minute proxy', async t => {
  const requests: string[] = []
  t.mock.method(globalThis, 'fetch', async (input: string) => {
    requests.push(input)
    if (new URL(input).hostname === 'web.ifzq.gtimg.cn') return new Response(null, { status: 501 })
    return new Response('var minute={"data":{"sh000001":{"data":{"date":"20261204","data":["0930 3675 100"]}}}};')
  })
  const { points } = await fetchIndexIntraday('sh000001', '1d')
  assert.deepEqual(requests, [
    'https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=sh000001',
    'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/minute/query?code=sh000001',
  ])
  assert.deepEqual(points.map(point => point.price), [3675])
})

test('daily chart retries a 501 with the Tencent proxy and sends a browser user agent', async t => {
  const requests: string[] = []
  t.mock.method(globalThis, 'fetch', async (input: string, init: RequestInit) => {
    const url = new URL(input)
    if (url.hostname === 'qt.gtimg.cn') return tencentResponse(url)
    requests.push(input)
    assert.match(new Headers(init.headers).get('User-Agent') ?? '', /Mozilla\/5\.0.*Chrome\/131\./)
    if (url.hostname === 'web.ifzq.gtimg.cn') return new Response(null, { status: 501 })
    return new Response(`kline_dayqfq=${JSON.stringify({ code: 0, data: { sz000001: { qfqday: tencentRows } } })};`)
  })
  const { bars } = await fetchDailyBarsAndStats('000001', 5)
  assert.deepEqual(requests, [
    'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sz000001,day,,,65,qfq',
    'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?param=sz000001,day,,,65,qfq',
  ])
  assert.equal(bars.length, 5)
  assert.equal(bars[0].ma60, 36.35)
})

test('daily chart calculates warm-up averages and interval statistics', async t => {
  t.mock.method(globalThis, 'fetch', async (input: string | URL) => tencentResponse(new URL(input)))
  const data = await fetchDailyBarsAndStats('000001', 5)
  assert.equal(data.bars.length, 5)
  assert.equal(data.bars[0].ma60, 36.35)
  assert.equal(data.stats.total_volume, (170 + 171 + 172 + 173 + 174) * 100)
  assert.equal(data.stats.period_high, 39.9)
  assert.equal(data.stats.median_close, 39.5)
  assert.equal(data.indicators.rsi14, 100)
  assert.equal(data.indicators.turnover, 2)
})

test('stock profiles merge company details with Tencent quotes and retain the directory fallback', async t => {
  let companyAvailable = true
  t.mock.method(globalThis, 'fetch', async (input: string | URL) => {
    const url = new URL(input)
    if (url.hostname === 'push2.eastmoney.com') return companyAvailable
      ? Response.json({ data: { f57: '000001', f58: '平安银行', f127: '银行Ⅱ', f189: 19910403 } })
      : new Response(null, { status: 503 })
    return tencentResponse(url)
  })
  const profile = await fetchQuickStockProfile('000001')
  assert.equal(profile.name, '平安银行')
  assert.equal(profile.listing_date, '1991-04-03')
  assert.equal(profile.industry, '银行Ⅱ')
  assert.equal(profile.quote?.amount, 123_456.78)
  companyAvailable = false
  const fallback = await fetchQuickStockProfile('000001')
  assert.equal(fallback.profile_source, '本地证券目录')
  assert.equal(fallback.industry, '银行')
  assert.equal(fallback.quote_cached, false)
})

test('router serves health, bootstrap and SPA assets with JSON 404s for unknown API routes', async () => {
  const health = await call('/health')
  assert.equal(health.status, 200)
  assert.equal((await health.json()).mode, 'cloudflare')
  const bootstrap = await call('/api/runtime/bootstrap')
  assert.equal(bootstrap.status, 200)
  assert.equal((await bootstrap.json()).instance_locked, false)
  for (const path of ['/api/nope', '/api/market/indices/sz000001/intraday']) {
    const response = await call(path)
    assert.equal(response.status, 404)
    assert.deepEqual(await response.json(), { detail: 'Not found' })
  }
  assert.equal(await (await call('/research')).text(), 'SPA asset')
  const insecure = await worker.fetch(new Request('http://worker.example.com/api/cloud/llm/test', { method: 'POST' }), env, ctx)
  assert.equal(insecure.status, 400)
})

test('missing BYOK settings yield a guidance message and done over HTTP 200 SSE', async () => {
  const result = await call('/api/cloud/team/chat', { message: '@行情分析师 查大盘', session_id: 11 })
  assert.equal(result.status, 200)
  assert.match(result.headers.get('Content-Type')!, /^text\/event-stream/)
  assert.equal(result.headers.get('Cache-Control'), 'no-cache')
  const events = frames(await result.text())
  assert.deepEqual(events.map(item => item.event), ['message', 'done'])
  assert.match(events[0].data.content, /系统设置 → 模型与智能体/)
  assert.equal(events[0].data.sender_role, 'market-analyst')
})

test('private resolved addresses and provider redirects never receive subsequent authenticated requests', async t => {
  let mode = 'private', providerCalls = 0
  let redirectMode: RequestRedirect | undefined
  t.mock.method(globalThis, 'fetch', async (input: string | URL, init?: RequestInit) => {
    const url = new URL(input)
    if (url.hostname === 'cloudflare-dns.com') {
      assert.equal(new Headers(init?.headers).has('Authorization'), false)
      if (mode === 'private' && url.searchParams.get('type') === '28') {
        return Response.json({ Status: 0, Answer: [{ type: 28, data: 'fd00::1' }] })
      }
      return dnsReply(url)
    }
    providerCalls++
    assert.equal(url.hostname, 'api.openai.com')
    redirectMode = init?.redirect
    return Response.redirect('https://127.0.0.1/v1/chat/completions', 302)
  })
  const target = { api_key: crypto.randomUUID(), base_url: 'https://api.openai.com/v1/', model: 'mock-model' }
  assert.equal((await call('/api/cloud/llm/test', target)).status, 400)
  assert.equal(providerCalls, 0)
  mode = 'redirect'
  const redirected = await call('/api/cloud/llm/test', target)
  assert.equal(redirected.status, 502)
  assert.equal(providerCalls, 1)
  assert.equal(redirectMode, 'manual')
  assert.equal((await redirected.text()).includes(target.api_key), false)
})

test('team makes a final completion without tools after four tool rounds', async t => {
  const target = { api_key: crypto.randomUUID(), base_url: 'https://api.openai.com/v1', model: 'mock-model' }
  let modelCalls = 0
  t.mock.method(globalThis, 'fetch', async (input: string | URL, init?: RequestInit) => {
    const url = new URL(input)
    if (url.hostname === 'cloudflare-dns.com') return dnsReply(url)
    modelCalls++
    const body = JSON.parse(String(init?.body))
    if (modelCalls <= 4) {
      assert.equal(body.tools.length, 9)
      return Response.json({ choices: [{ message: { tool_calls: [{ id: `call-${modelCalls}`, type: 'function',
        function: { name: 'get_portfolio_and_journal', arguments: '{}' } }] } }] })
    }
    assert.equal(body.tools, undefined)
    return Response.json({ choices: [{ message: { content: '本轮已完成。' } }] })
  })
  const response = await call('/api/cloud/team/chat', { message: '看持仓', llm_config: { default_target: target } })
  const events = frames(await response.text())
  assert.equal(modelCalls, 5)
  assert.equal(events.filter(item => item.event === 'tool_call').length, 4)
  assert.equal(events.at(-2)?.data.content, '本轮已完成。')
  assert.equal(events.at(-1)?.event, 'done')
})

test('role-specific BYOK chat sends results into the loop and emits all seven Living Canvas kinds', async t => {
  const target = { api_key: crypto.randomUUID(), base_url: 'https://api.openai.com/v1', model: 'role-model' }
  const calls = [
    ['lookup_stock', { q: '600519' }], ['get_live_quote', { symbol: '600519' }],
    ['get_daily_bars_and_stats', { symbol: '600519', days: 10 }], ['get_intraday_chart', { index_code: 'sh000001' }],
    ['compare_stocks', { symbols: ['600519', '000001'], days: 10 }], ['get_market_overview', {}],
    ['run_strategy_backtest', { symbol: '600519', strategy_id: 'dual_ma' }], ['get_portfolio_and_journal', {}],
    ['present_canvas_view', { kind: 'table', title: '表格', columns: ['Item'], rows: [{ Item: 1 }] }],
    ['present_canvas_view', { kind: 'metrics', title: '指标', metrics: [{ label: 'Sample', value: 50 }] }],
  ] as const
  let modelCalls = 0
  t.mock.method(globalThis, 'fetch', async (input: string | URL, init?: RequestInit) => {
    const url = new URL(input)
    if (url.hostname === 'cloudflare-dns.com') return dnsReply(url)
    if (url.hostname !== 'api.openai.com') return tencentResponse(url)
    const posted = JSON.parse(String(init?.body))
    assert.equal(new Headers(init?.headers).get('Authorization'), `Bearer ${target.api_key}`)
    assert.equal(url.pathname, '/v1/chat/completions')
    assert.equal(posted.model, 'role-model')
    assert.equal(posted.tools.length, 9)
    assert.equal(JSON.stringify(posted).includes(target.api_key), false)
    const makeCalls = (offset: number) => calls.slice(offset, offset + 5).map(([name, args], i) => ({
      id: `call-${offset + i}`, type: 'function', function: { name, arguments: JSON.stringify(args) },
    }))
    modelCalls++
    if (modelCalls === 1) return Response.json({ choices: [{ message: { tool_calls: makeCalls(0) } }] })
    if (modelCalls === 2) return Response.json({ choices: [{ message: { tool_calls: makeCalls(5) } }] })
    assert.ok(posted.messages.some((item: { role: string; content: string }) => item.role === 'tool' && item.content.includes('112233')))
    return Response.json({ choices: [{ message: { content: `证据已展示 ${target.api_key}` } }] })
  })
  const response = await call('/api/cloud/team/chat', { message: '@量化研究员 查数据', session_id: 31,
    portfolio_context: { cash: 112233 }, llm_config: { roles: { 'quant-researcher': target } } })
  const output = await response.text()
  assert.equal(output.includes(target.api_key), false)
  assert.equal(modelCalls, 3)
  const events = frames(output)
  const artifacts = events.filter(item => item.event === 'artifact')
  assert.deepEqual(artifacts.map(item => item.data.payload.kind), ['kline', 'intraday', 'compare', 'market', 'strategy', 'table', 'metrics'])
  assert.ok(artifacts.every(item => item.data.session_id === 31 && item.data.artifact_type === 'research_evidence'))
  assert.equal(artifacts[2].data.payload.result.series[0].values[0].value, 100)
  assert.ok(artifacts[4].data.payload.result.backtest.equity_curve[0].equity)
  assert.equal(events.filter(item => item.event === 'tool_result' && item.data.error).length, 0)
  assert.equal(events.at(-2)?.data.sender_role, 'quant-researcher')
  assert.equal(events.at(-1)?.event, 'done')
})

test('BYOK test, model discovery and partial stock analysis return the frontend response shapes', async t => {
  const target = { api_key: crypto.randomUUID(), base_url: 'https://api.openai.com/v1', model: 'mock-model' }
  t.mock.method(globalThis, 'fetch', async (input: string | URL, init?: RequestInit) => {
    const url = new URL(input)
    if (url.hostname === 'cloudflare-dns.com') return dnsReply(url)
    if (url.hostname !== 'api.openai.com') return tencentResponse(url)
    assert.equal(init?.cache, 'no-store')
    if (url.pathname === '/v1/models') return Response.json({ data: [{ id: 'z' }, { id: 'a' }, { id: 'a' }] })
    const body = JSON.parse(String(init?.body))
    const content = body.max_tokens === 16 ? 'OK' : '```json\n{"rating":"BUY", "score":71}\n```'
    return Response.json({ choices: [{ message: { content } }] })
  })
  assert.deepEqual(await (await call('/api/cloud/llm/test', target)).json(), { ok: true, model: 'mock-model', reply: 'OK' })
  assert.deepEqual(await (await call('/api/cloud/llm/models', { ...target, model: '' })).json(), { source: 'live', models: ['a', 'z'] })
  const report = await (await call('/api/cloud/llm/analyze', { kind: 'stock_report', payload: { symbol: '000001' }, llm_target: target })).json()
  assert.equal(report.rating, 'BUY')
  assert.equal(report.score, 71)
  assert.equal(report.symbol, '000001')
  assert.equal(report.suggested_position_pct, 0)
  assert.match(report.fundamental_summary, /未取得/)
})
