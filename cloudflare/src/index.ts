import { runBacktest, STRATEGY_TEMPLATES } from './backtest.ts'
import { ApiError, dayCount, readJson } from './http.ts'
import { type CloudLlmTarget, createCloudTeamChatStream, fetchLlmModels, runCloudAnalyze, testLlmConnection } from './llm.ts'
import { fetchIndexIntraday, fetchLiveQuotes, fetchMarketOverview, fetchMarketRadar, fetchQuickStockChart,
  fetchQuickStockProfile, fetchStockIntraday, fetchStockOverview, intradaySpan, lookupStocks } from './market.ts'

export interface Env {
  ASSETS: Fetcher
}

const json = (data: unknown, status = 200) => Response.json(data, { status, headers: { 'Cache-Control': 'no-store' } })
const notFound = () => json({ detail: 'Not found' }, 404)

function decodeParam(value: string): string {
  try { return decodeURIComponent(value) } catch { throw new ApiError(400, 'URL 参数格式无效。') }
}

function cloudBody(request: Request, url: URL, limit: number) {
  if (url.protocol !== 'https:') throw new ApiError(400, 'BYOK 接口需要 HTTPS。')
  return readJson(request.body, limit)
}

async function route(request: Request, url: URL, env: Env) {
  const path = url.pathname
  const query = url.searchParams
  const signal = request.signal
  if (request.method === 'GET') {
    switch (path) {
      case '/health': return json({ status: 'ok', service: 'makemoney-cloudflare', mode: 'cloudflare' })
      case '/api/runtime/bootstrap': return json({ session_token: 'cloud-byok', mode: 'cloudflare', instance_locked: false })
      case '/api/market/overview': return json(await fetchMarketOverview(query.get('include_radar') !== 'false', signal))
      case '/api/market/radar': return json(await fetchMarketRadar(signal))
      case '/api/stocks/lookup':
      case '/api/stocks/search': return json(await lookupStocks(query.get('q') ?? '', signal))
      case '/api/stocks/quotes/live': {
        const symbols = (query.get('symbols') ?? '').split(',').map(value => value.trim()).filter(Boolean)
        if (symbols.length > 200) throw new ApiError(400, '每次最多查询 200 只股票。')
        return json({ quotes: await fetchLiveQuotes(symbols, signal) })
      }
      case '/api/strategies/templates': return json({ templates: STRATEGY_TEMPLATES })
    }

    const index = /^\/api\/market\/indices\/([^/]+)\/intraday$/.exec(path)
    if (index) return json(await fetchIndexIntraday(decodeParam(index[1]), intradaySpan(query.get('span')), signal))

    const stock = /^\/api\/stocks\/([^/]+)\/(profile|intraday|chart|overview)$/.exec(path)
    if (stock) {
      const symbol = decodeParam(stock[1])
      switch (stock[2]) {
        case 'profile': return json(await fetchQuickStockProfile(symbol, signal))
        case 'intraday': return json(await fetchStockIntraday(symbol, intradaySpan(query.get('span')), signal))
        case 'chart': return json(await fetchQuickStockChart(symbol, dayCount(query.get('days'), 60), signal))
        case 'overview': return json(await fetchStockOverview(symbol, dayCount(query.get('days'), 180), signal))
      }
    }
  }

  if (request.method === 'POST') {
    if (path === '/api/strategies/backtest') return json(await runBacktest(await readJson(request.body, 32_768), signal))
    switch (path) {
      case '/api/cloud/llm/test':
        return json(await testLlmConnection(await cloudBody(request, url, 16_384) as CloudLlmTarget, signal))
      case '/api/cloud/llm/models':
        return json(await fetchLlmModels(await cloudBody(request, url, 16_384) as CloudLlmTarget, signal))
      case '/api/cloud/llm/analyze':
        return json(await runCloudAnalyze(await cloudBody(request, url, 512_000), signal))
      case '/api/cloud/team/chat': {
        const stream = createCloudTeamChatStream(await cloudBody(request, url, 512_000), signal)
        return new Response(stream, { headers: { 'Content-Type': 'text/event-stream; charset=utf-8',
          'Cache-Control': 'no-cache', 'X-Content-Type-Options': 'nosniff' } })
      }
    }
  }

  if (path === '/api' || path.startsWith('/api/')) return notFound()
  return env.ASSETS.fetch(request)
}

export default {
  async fetch(request: Request, env: Env, _ctx: ExecutionContext): Promise<Response> {
    const url = new URL(request.url)
    const id = crypto.randomUUID()
    const start = Date.now()
    const surface = url.pathname.startsWith('/api/cloud/') ? 'cloud' : url.pathname.startsWith('/api/') ? 'api'
      : url.pathname === '/health' ? 'health' : 'assets'
    let response: Response
    try {
      response = await route(request, url, env)
    } catch (error) {
      const status = error instanceof ApiError ? error.status : 500
      console.log(JSON.stringify({ event: 'request_error', request_id: id, surface, status }))
      response = json({ detail: error instanceof ApiError ? error.message : '服务暂时不可用。' }, status)
    }
    console.log(JSON.stringify({ event: 'request', request_id: id, surface, status: response.status, duration_ms: Date.now() - start }))
    return response
  },
} satisfies ExportedHandler<Env>
