export const cloudStoragePrefix = 'makemoney:cloud:'
const llmKey = cloudStoragePrefix + 'llm'
export const cloudLlmUpdated = 'makemoney:cloud-llm-updated'

export type CloudAgentRole = 'manager' | 'market-analyst' | 'quant-researcher' | 'risk-portfolio-advisor'

export const CLOUD_ROLE_NAMES: Record<CloudAgentRole, string> = {
  manager: '投研经理',
  'market-analyst': '行情分析师',
  'quant-researcher': '量化研究员',
  'risk-portfolio-advisor': '风控与持仓顾问',
}

export interface CloudLlmProvider {
  id: string
  name: string
  vendor: string
  base_url: string
  api_key: string
  default_model: string
}

export interface CloudLlmState {
  providers: CloudLlmProvider[]
  default_provider_id: string
  default_model: string
  roles: Partial<Record<CloudAgentRole, { provider_id: string; model: string }>>
}

export interface CloudLlmTarget {
  provider?: string
  base_url: string
  api_key: string
  model: string
}

export const CLOUD_VENDOR_PRESETS = [
  { vendor: 'deepseek', name: 'DeepSeek', base_url: 'https://api.deepseek.com/v1', default_model: 'deepseek-chat' },
  { vendor: 'openai', name: 'OpenAI', base_url: 'https://api.openai.com/v1', default_model: 'gpt-4o-mini' },
  { vendor: 'qwen', name: '阿里百炼 Qwen', base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', default_model: 'qwen-plus' },
  { vendor: 'moonshot', name: 'Moonshot Kimi', base_url: 'https://api.moonshot.cn/v1', default_model: 'moonshot-v1-8k' },
  { vendor: 'glm', name: '智谱 GLM', base_url: 'https://open.bigmodel.cn/api/paas/v4', default_model: 'glm-4-plus' },
  { vendor: 'gemini', name: 'Gemini OpenAI 兼容', base_url: 'https://generativelanguage.googleapis.com/v1beta/openai', default_model: 'gemini-2.5-flash' },
  { vendor: 'minimax', name: 'MiniMax', base_url: 'https://api.minimax.chat/v1', default_model: 'MiniMax-Text-01' },
  { vendor: 'custom', name: '自定义 OpenAI 兼容', base_url: '', default_model: '' },
]

export function readCloudJson<T>(key: string, fallback: T): T {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key) ?? 'null')
    return value && typeof value === 'object' && !Array.isArray(value) ? value as T : fallback
  } catch {
    return fallback
  }
}

export function loadCloudLlmState(): CloudLlmState {
  const empty: CloudLlmState = { providers: [], default_provider_id: '', default_model: '', roles: {} }
  const saved = readCloudJson(llmKey, empty)
  return Array.isArray(saved.providers) && saved.roles ? saved : empty
}

export function saveCloudLlmState(next: CloudLlmState) {
  localStorage.setItem(llmKey, JSON.stringify(next))
  window.dispatchEvent(new Event(cloudLlmUpdated))
}

export function clearCloudLlmKeys() {
  const state = loadCloudLlmState()
  saveCloudLlmState({ ...state, providers: state.providers.map(provider => ({ ...provider, api_key: '' })) })
}

export function resetCloudWorkspace() {
  for (let index = localStorage.length - 1; index >= 0; index--) {
    const key = localStorage.key(index)
    if (key?.startsWith(cloudStoragePrefix)) localStorage.removeItem(key)
  }
  window.dispatchEvent(new Event(cloudLlmUpdated))
}

export function cloudLlmTarget(provider: CloudLlmProvider, model = provider.default_model): CloudLlmTarget {
  return { provider: provider.vendor, base_url: provider.base_url, api_key: provider.api_key, model }
}

export function buildCloudLlmPayload() {
  const state = loadCloudLlmState()
  const providers = state.providers.filter(provider => provider.api_key && provider.base_url && provider.default_model)
  const selected = providers.find(provider => provider.id === state.default_provider_id)
  const fallback = selected ?? providers[0]
  const roles: Partial<Record<CloudAgentRole, CloudLlmTarget>> = {}
  for (const role of Object.keys(CLOUD_ROLE_NAMES) as CloudAgentRole[]) {
    const route = state.roles[role]
    const provider = providers.find(item => item.id === route?.provider_id)
    if (provider) roles[role] = cloudLlmTarget(provider, route?.model || provider.default_model)
  }
  return { default_target: fallback && cloudLlmTarget(fallback, (selected && state.default_model) || fallback.default_model), roles }
}

export function isCloudLlmConfigured() {
  return Boolean(buildCloudLlmPayload().default_target)
}
