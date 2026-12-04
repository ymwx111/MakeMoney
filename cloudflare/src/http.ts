export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

export function record(value: unknown): Record<string, unknown> {
  return isRecord(value) ? value : {}
}

export function asText(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

export function numberOrNull(value: unknown): number | null {
  if (typeof value !== 'number' && !(typeof value === 'string' && value.trim())) return null
  const result = Number(value)
  return Number.isFinite(result) ? result : null
}

export function dayCount(value: unknown, fallback: number): number {
  if (value == null) return fallback
  const days = numberOrNull(value)
  if (days === null || !Number.isInteger(days)) throw new ApiError(400, 'days 必须为整数。')
  return Math.min(600, Math.max(1, days))
}

export function round(value: number, places = 4): number {
  return Number(value.toFixed(places))
}

export function publicError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback
}

export function numericId(): number {
  return parseInt(crypto.randomUUID().replaceAll('-', '').slice(0, 12), 16)
}

export async function readJson(body: ReadableStream<Uint8Array> | null, limit: number): Promise<unknown> {
  if (!body) throw new ApiError(400, '需要 JSON 请求体。')
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let text = '', bytes = 0
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      bytes += value.byteLength
      if (bytes > limit) throw new ApiError(413, 'JSON 数据过大。')
      text += decoder.decode(value, { stream: true })
    }
    return JSON.parse(text + decoder.decode())
  } catch (error) {
    void reader.cancel().catch(() => {})
    if (error instanceof ApiError) throw error
    throw new ApiError(400, 'JSON 数据无效。')
  } finally {
    reader.releaseLock()
  }
}
