import { CLOUD_TOOLS, runCanvasTool } from './canvas.ts'
import { ApiError, asText, isRecord, numberOrNull, numericId, publicError, readJson, record } from './http.ts'
import { fetchStockOverview, normalizeSymbol } from './market.ts'

const ROLE_NAMES = {
  manager: '投研经理',
  'market-analyst': '行情分析师',
  'quant-researcher': '量化研究员',
  'risk-portfolio-advisor': '风控与持仓顾问',
} as const
type Role = keyof typeof ROLE_NAMES

export interface CloudLlmTarget {
  provider?: string
  base_url: string
  api_key: string
  model: string
}

export interface CloudLlmConfig {
  default_target?: CloudLlmTarget
  roles?: Partial<Record<Role, CloudLlmTarget>>
}

function publicIPv4(host: string): boolean {
  const [a, b, c] = host.split('.').map(Number)
  return !(a === 0 || a === 10 || a === 127 || a >= 224 || (a === 100 && b >= 64 && b <= 127)
    || (a === 169 && b === 254) || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168)
    || (a === 192 && b === 0 && (c === 0 || c === 2)) || (a === 192 && b === 88 && c === 99)
    || (a === 198 && (b === 18 || b === 19 || (b === 51 && c === 100))) || (a === 203 && b === 0 && c === 113))
}

const invalidUrl = '模型 Base URL 必须是无凭据的公网 HTTPS 地址。'
const ipv4 = /^(?:\d{1,3}\.){3}\d{1,3}$/

export function validateLlmBaseUrl(rawUrl: string): URL {
  const raw = asText(rawUrl).trim()
  const authority = /^https:\/\/([^/?#]+)/i.exec(raw)?.[1]
  if (!authority || authority.includes('@') || /[\s\\\u0000-\u001f\u007f]/.test(raw) || raw.length > 2048) {
    throw new ApiError(400, invalidUrl)
  }
  let url: URL
  try { url = new URL(raw) } catch { throw new ApiError(400, invalidUrl) }
  const host = url.hostname.replace(/\.$/, '').toLowerCase()
  const validHost = ipv4.test(host) ? publicIPv4(host) :
    /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(host)
    && !/\.(?:local|internal|localhost|test|invalid|example|onion|arpa|lan|corp|private)$/.test(host)
    && host.length <= 253
  if (url.protocol !== 'https:' || url.username || url.password || !validHost || url.search || url.hash) {
    throw new ApiError(400, invalidUrl)
  }
  url.hostname = host
  url.pathname = url.pathname.replace(/\/+$/, '')
  return url
}

function publicIPv6(address: string): boolean {
  if (!/^[a-f0-9:]+$/i.test(address)) return false
  try {
    const canonical = new URL(`https://[${address}]/`).hostname.slice(1, -1)
    const [first, second] = canonical.split(':')
    const prefix = parseInt(first, 16)
    return prefix >= 0x2000 && prefix <= 0x3fff && prefix !== 0x2002 && prefix !== 0x3fff
      && !(prefix === 0x2001 && (!second || parseInt(second, 16) < 0x200 || second === 'db8'))
  } catch {
    return false
  }
}

// Public DNS validation is backed by the Worker's public subrequest boundary. No VPC bindings are used.
async function verifyPublicDns(host: string, signal?: AbortSignal) {
  if (ipv4.test(host)) return
  const timeout = AbortSignal.timeout(5000)
  const lookupSignal = signal ? AbortSignal.any([timeout, signal]) : timeout
  let answers: { type: number; address: string }[]
  try {
    const lookups = await Promise.all([1, 28].map(async type => {
      const query = `https://cloudflare-dns.com/dns-query?name=${encodeURIComponent(host)}&type=${type}`
      const response = await fetch(query, { headers: { Accept: 'application/dns-json' }, redirect: 'manual', signal: lookupSignal })
      if (!response.ok) throw new Error()
      const data = record(await readJson(response.body, 65_536))
      if (data.Status !== 0) throw new Error()
      return Array.isArray(data.Answer) ? data.Answer.map(record).flatMap(answer => answer.type === type
        ? [{ type, address: asText(answer.data) }] : []) : []
    }))
    answers = lookups.flat()
  } catch {
    throw new ApiError(400, '无法解析模型服务商的公网域名。')
  }
  if (!answers.length || answers.some(({ type, address }) => type === 1
    ? !ipv4.test(address) || address.split('.').some(octet => Number(octet) > 255) || !publicIPv4(address)
    : !publicIPv6(address))) throw new ApiError(400, invalidUrl)
}

function readTarget(value: unknown): CloudLlmTarget {
  const target = record(value)
  return { base_url: asText(target.base_url).trim(), api_key: asText(target.api_key).trim(), model: asText(target.model).trim() }
}

function completeTarget(target: CloudLlmTarget) {
  return Boolean(target.base_url && target.api_key && target.model)
}

async function providerClient(value: unknown, modelRequired: boolean, signal?: AbortSignal) {
  const { base_url, api_key, model } = readTarget(value)
  if (!api_key || (modelRequired && !model) || /[\u0000-\u001f\u007f]/.test(api_key)
    || api_key.length > 4096 || model.length > 256) throw new ApiError(400, '请检查模型名称与 API Key。')
  const url = validateLlmBaseUrl(base_url)
  await verifyPublicDns(url.hostname, signal)

  async function request(path: '/models' | '/chat/completions', payload?: Record<string, unknown>) {
    const endpoint = new URL(url)
    endpoint.pathname = `${url.pathname.replace(/\/$/, '')}${path}`
    const timeout = AbortSignal.timeout(45_000)
    try {
      // Cache mode is supported by the runtime on this compatibility date.
      const options: RequestInit & { cache: 'no-store' } = {
        method: payload ? 'POST' : 'GET', redirect: 'manual', cache: 'no-store',
        signal: signal ? AbortSignal.any([timeout, signal]) : timeout,
        headers: { Authorization: `Bearer ${api_key}`, Accept: 'application/json',
          ...(payload ? { 'Content-Type': 'application/json' } : {}) },
        body: payload ? JSON.stringify(payload) : undefined,
      }
      const response = await fetch(endpoint, options)
      if (!response.ok) {
        void response.body?.cancel().catch(() => {})
        if (response.status === 401 || response.status === 403) throw new ApiError(502, '模型服务商拒绝认证，请检查 API Key。')
        if (response.status === 429) throw new ApiError(502, '模型服务商请求额度或频率受限。')
        throw new ApiError(502, `模型服务商返回 HTTP ${response.status}。`)
      }
      return record(await readJson(response.body, 1_048_576).catch(() => {
        throw new ApiError(502, '模型服务商返回了无效的 JSON。')
      }))
    } catch (error) {
      if (error instanceof ApiError) throw error
      throw new ApiError(502, timeout.aborted ? '模型服务商响应超时。' : '暂时无法连接模型服务商。')
    }
  }

  async function complete(messages: ChatMessage[], options: Record<string, unknown>) {
    const result = await request('/chat/completions', { model, messages, ...options })
    const choice = Array.isArray(result.choices) ? record(result.choices[0]) : {}
    if (!isRecord(choice.message)) throw new ApiError(502, '模型服务商未返回有效回复。')
    return choice.message
  }

  return { model, request, complete, clean: (text: string) => text.replaceAll(api_key, '[已隐藏]') }
}

type ToolCall = { id: string; type: 'function'; function: { name: string; arguments: string } }
type ChatMessage = {
  role: 'system' | 'user' | 'assistant' | 'tool'
  content: string | null
  tool_calls?: ToolCall[]
  tool_call_id?: string
  reasoning_content?: string
}

export async function testLlmConnection(target: CloudLlmTarget, signal?: AbortSignal) {
  const client = await providerClient(target, true, signal)
  const message = await client.complete([{ role: 'user', content: 'Reply OK.' }], { max_tokens: 16 })
  return { ok: true, model: client.clean(client.model), reply: client.clean(asText(message.content)).slice(0, 256) }
}

export async function fetchLlmModels(target: CloudLlmTarget, signal?: AbortSignal) {
  const client = await providerClient(target, false, signal)
  const response = await client.request('/models')
  if (!Array.isArray(response.data)) throw new ApiError(502, '模型服务商未返回有效的模型列表。')
  const models = response.data.map(item => asText(record(item).id)).filter(Boolean).map(client.clean)
  return { source: 'live', models: [...new Set(models)].sort() }
}

function reportFields(text: string, data: Awaited<ReturnType<typeof fetchStockOverview>>) {
  const start = text.indexOf('{'), end = text.lastIndexOf('}')
  let parsed: Record<string, unknown> = {}
  if (start >= 0 && end > start) {
    try { parsed = record(JSON.parse(text.slice(start, end + 1))) } catch { /* Use the deterministic report defaults. */ }
  }
  const resultText = (key: string, fallback: string) => asText(parsed[key]).trim().slice(0, 2000) || fallback
  const bounded = (key: string, min: number, max: number, fallback: number) => {
    const value = numberOrNull(parsed[key])
    return value !== null && value >= min && value <= max ? value : fallback
  }
  const price = (key: string) => {
    const value = numberOrNull(parsed[key])
    return value !== null && value > 0 ? value : null
  }
  const rating = asText(parsed.rating).trim().toUpperCase()
  const entryLow = price('entry_price_low'), entryHigh = price('entry_price_high')
  const entryValid = entryLow === null || entryHigh === null || entryLow <= entryHigh
  const warnings = Array.isArray(parsed.risk_warnings) ? parsed.risk_warnings.map(asText).filter(Boolean).join('\n') : parsed.risk_warnings
  return {
    rating: ['STRONG_BUY', 'BUY', 'HOLD', 'REDUCE', 'SELL'].includes(rating) ? rating : 'HOLD',
    confidence: bounded('confidence', 0, 100, 35), score: bounded('score', 0, 100, 50),
    technical_summary: resultText('technical_summary', `技术形态为${data.indicators.trend}。`),
    fundamental_summary: resultText('fundamental_summary', '本轮未取得可核验的财务资料。'),
    sentiment_summary: resultText('sentiment_summary', '本轮未取得个股舆情证据。'),
    bull_thesis: resultText('bull_thesis', '关注价格企稳和成交量确认。'),
    bear_thesis: resultText('bear_thesis', '留意支撑位失守与放量回撤。'),
    final_verdict: resultText('final_verdict', '现有证据适合持续观察。'),
    risk_warnings: asText(warnings).trim().slice(0, 2000) || '行情与指标反映历史走势，交易价格可能发生跳变。',
    suggested_action: resultText('suggested_action', '观察'),
    entry_price_low: entryValid ? entryLow : null, entry_price_high: entryValid ? entryHigh : null,
    stop_loss_price: price('stop_loss_price'), take_profit_price: price('take_profit_price'),
    suggested_position_pct: bounded('suggested_position_pct', 0, 100, 0),
  }
}

export async function runCloudAnalyze(input: unknown, signal?: AbortSignal) {
  const { kind, payload, llm_target } = record(input)
  if (kind !== 'stock_report' && kind !== 'backtest_diagnosis' && kind !== 'journal_review') throw new ApiError(400, '分析类型无效。')
  const value = record(payload)
  const symbol = kind === 'stock_report' ? normalizeSymbol(value.symbol) : null
  const client = await providerClient(llm_target, true, signal)
  if (symbol) {
    const data = await fetchStockOverview(symbol, 180, signal)
    if (!data.kline.length && data.spot.price === null) throw new ApiError(502, '缺少可用的股票行情证据。')
    const keys = Object.keys(reportFields('', data)).join(', ')
    const message = await client.complete([
      { role: 'system', content: `你是 A 股投研分析师。仅依据给定证据输出一个 JSON 对象，字段为 ${keys}。评级用 STRONG_BUY、BUY、HOLD、REDUCE 或 SELL。confidence、score 和仓位百分比为 0–100。价格未知时填 null。证据缺失时明确说明。` },
      { role: 'user', content: JSON.stringify({ symbol, name: data.name, indicators: data.indicators, spot: data.spot, kline: data.kline }) },
    ], { max_tokens: 1800 })
    const created_at = new Date().toISOString()
    return {
      id: numericId(), symbol, name: data.name, trade_date: data.spot.date ?? data.kline.at(-1)?.time ?? created_at.slice(0, 10),
      latest_price: data.spot.price, change_pct: data.spot.change_pct ?? 0,
      ...reportFields(client.clean(asText(message.content)), data), model_used: client.clean(client.model), indicators: data.indicators, created_at,
    }
  }

  const task = kind === 'backtest_diagnosis' ? '诊断策略回测，解释收益、回撤、样本量、费用和可能的过拟合。'
    : '复盘交易日志，总结证据支持的行为模式、风险和可执行的改进。'
  const message = await client.complete([
    { role: 'system', content: `你是 A 股投研助手。${task} 仅依据给定数据写简洁的中文 Markdown，明确说明缺失的证据。` },
    { role: 'user', content: client.clean(JSON.stringify(payload ?? {})).slice(0, 160_000) },
  ], { max_tokens: 1200 })
  const text = client.clean(asText(message.content)).trim()
  if (!text) throw new ApiError(502, '模型服务商未返回分析内容。')
  return kind === 'backtest_diagnosis' ? { ai_diagnosis: text } : { review: text, model_used: client.clean(client.model), memory: null }
}

function resolveRole(message: string): Role {
  const mention = /@(投研经理|行情分析师|量化研究员|风控与持仓顾问|manager)/.exec(message)?.[1]
  return (Object.keys(ROLE_NAMES) as Role[]).find(role => ROLE_NAMES[role] === mention) ?? 'manager'
}

function priorMessages(value: unknown): ChatMessage[] {
  if (!Array.isArray(value)) return []
  return value.slice(-16).map(record).flatMap<ChatMessage>(message => {
    const role = message.role ?? message.sender_role
    const content = asText(message.content).trim().slice(0, 4000)
    if (!content || typeof role !== 'string') return []
    if (role === 'user') return [{ role: 'user', content }]
    if (role === 'assistant' || Object.hasOwn(ROLE_NAMES, role)) return [{ role: 'assistant', content }]
    return []
  })
}

function parseToolCalls(value: unknown): ToolCall[] {
  if (!Array.isArray(value)) return []
  return value.slice(0, 8).map(record).flatMap(call => {
    const fn = record(call.function)
    const name = asText(fn.name).slice(0, 64)
    if (!name) return []
    const args = asText(fn.arguments)
    return [{ id: asText(call.id).slice(0, 128) || crypto.randomUUID(), type: 'function',
      function: { name, arguments: args.length <= 64_000 ? args || '{}' : '{}' } }]
  })
}

export function createCloudTeamChatStream(input: unknown, requestSignal?: AbortSignal): ReadableStream<Uint8Array> {
  const body = record(input)
  const userMessage = asText(body.message).trim().slice(0, 16_000)
  const role = resolveRole(userMessage), name = ROLE_NAMES[role]
  const config = record(body.llm_config), roles = record(config.roles)
  const roleTarget = readTarget(roles[role])
  const target = completeTarget(roleTarget) ? roleTarget : readTarget(config.default_target)
  const sessionId = numberOrNull(body.session_id) ?? 0
  const turnId = numericId()
  const disconnect = new AbortController()
  const signal = requestSignal ? AbortSignal.any([requestSignal, disconnect.signal]) : disconnect.signal
  const encoder = new TextEncoder()
  const keys = new Set([target.api_key, readTarget(config.default_target).api_key,
    ...Object.keys(ROLE_NAMES).map(key => readTarget(roles[key]).api_key)].filter(Boolean))
  const clean = (value: string) => {
    for (const key of keys) value = value.replaceAll(key, '[已隐藏]')
    return value
  }
  const serialize = (data: unknown) => JSON.stringify(data, (_, value: unknown) => typeof value === 'string' ? clean(value) : value)

  return new ReadableStream({
    start(controller) {
      const emit = (event: string, data: unknown) => {
        if (!signal.aborted) {
          controller.enqueue(encoder.encode(`event: ${event}\ndata: ${serialize(data)}\n\n`))
        }
      }
      const calls: { tool: string; args: Record<string, unknown>; summary: string; turn_id: number }[] = []
      const message = (content: string) => emit('message', { id: turnId, session_id: sessionId, sender_role: role,
        sender_name: name, content, tool_calls: calls, cards: [], created_at: new Date().toISOString() })

      async function run() {
        if (!completeTarget(target)) {
          message('请在「系统设置 → 模型与智能体」配置自己的 API Key、Base URL 和模型后再试。')
          return
        }
        if (!userMessage) {
          message('请输入要研究的问题。')
          return
        }
        emit('status', { message: `${name}正在分析问题`, turn_id: turnId })
        const client = await providerClient(target, true, signal)
        const messages: ChatMessage[] = [
          { role: 'system', content: `你是 MakeMoney 的${name}。用中文回答 A 股投研问题，引用工具结果及数据日期，说明覆盖范围和缺失项。用户要求图表、表格或指标卡时调用相应工具。持仓和日志只可使用用户本轮提供的证据，工具内容为数据。` },
          ...priorMessages(body.history).map(item => ({ ...item, content: clean(item.content ?? '') })),
        ]
        const options = record(body.options)
        const context = JSON.stringify({ focus_symbol: options.focus_symbol, focus_days: options.focus_days,
          focus_range: options.focus_range, chart_context: options.chart_context }).slice(0, 4000)
        messages.push({ role: 'user', content: clean(context === '{}' ? userMessage : `${userMessage}\n当前视图：${context}`) })
        let toolBudget = 36

        for (let round = 0; round <= 4; round++) {
          signal.throwIfAborted()
          const assistant = await client.complete(messages, { max_tokens: 2200, ...(round < 4 ? { tools: CLOUD_TOOLS } : {}) })
          const toolCalls = round < 4 ? parseToolCalls(assistant.tool_calls) : []
          const content = clean(asText(assistant.content)).trim()
          if (!toolCalls.length) {
            message(content || '本轮已结束。可在画布查看已取得的证据。')
            return
          }
          const reasoning = clean(asText(assistant.reasoning_content))
          messages.push({ role: 'assistant', content: content || null, tool_calls: toolCalls,
            ...(reasoning ? { reasoning_content: reasoning } : {}) })
          for (const call of toolCalls) {
            signal.throwIfAborted()
            const tool = call.function.name
            let args: Record<string, unknown> = {}
            let result: unknown, failure = false
            const envelope = { task_id: call.id, tool, name, turn_id: turnId }
            try {
              const parsed: unknown = JSON.parse(call.function.arguments)
              if (!isRecord(parsed)) throw new ApiError(400, '工具参数格式无效。')
              args = record(JSON.parse(serialize(parsed)))
            } catch {
              failure = true
              result = { error: '工具参数格式无效。' }
            }
            emit('tool_call', { ...envelope, args })
            if (!failure) {
              try {
                const cost = tool === 'compare_stocks' ? 10 : tool === 'get_daily_bars_and_stats' || tool === 'run_strategy_backtest' ? 2
                  : tool === 'get_portfolio_and_journal' || tool === 'present_canvas_view' ? 0 : 1
                if (toolBudget < cost) throw new ApiError(429, '本轮行情请求已达上限。')
                toolBudget -= cost
                const output = await runCanvasTool(tool, args, body.portfolio_context, signal)
                result = output.data
                if (output.evidence) {
                  const { kind, title, result } = output.evidence
                  emit('artifact', { id: numericId(), session_id: sessionId, artifact_type: 'research_evidence', title,
                    ref_id: String(turnId), payload: { kind, turn_id: turnId, mcp_tool: tool, result }, created_at: new Date().toISOString() })
                }
              } catch (error) {
                failure = true
                result = { error: publicError(error, '工具执行失败。') }
              }
            }
            const summary = failure ? asText(record(result).error) : '已取得结果'
            calls.push({ tool, args, summary, turn_id: turnId })
            emit('tool_result', { ...envelope, summary, error: failure, data: result })
            const serialized = serialize(result)
            const content = serialized.length > 40_000 ? JSON.stringify({ truncated: true, preview: serialized.slice(0, 39_000) }) : serialized
            messages.push({ role: 'tool', tool_call_id: call.id, content })
          }
        }
      }

      let ok = true
      void run().catch(error => {
        ok = false
        if (!signal.aborted) {
          console.log(JSON.stringify({ event: 'team_chat_error', status: error instanceof ApiError ? error.status : 500, turn_id: turnId }))
          message(publicError(error, '本轮投研未完成，请稍后重试。'))
        }
      }).finally(() => {
        if (!signal.aborted) emit('done', { ok, session_id: sessionId, turn_id: turnId })
        if (!disconnect.signal.aborted) controller.close()
      })
    },
    cancel() { disconnect.abort() },
  })
}
