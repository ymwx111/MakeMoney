import { useEffect, useId, useState, type FormEvent } from 'react'
import { KeyRound, ShieldCheck } from 'lucide-react'
import { api } from '../api/client'
import {
  clearCloudLlmKeys, cloudLlmTarget, cloudLlmUpdated, CLOUD_ROLE_NAMES, CLOUD_VENDOR_PRESETS,
  loadCloudLlmState, saveCloudLlmState, type CloudAgentRole, type CloudLlmProvider, type CloudLlmState,
} from '../api/cloudStore'
import { WorkbenchDialog } from './WorkbenchDialog'
import { fieldClass, panelClass, primaryButton, secondaryButton, selectClass } from './workbenchStyles'

const fieldLabel = 'min-w-0 text-xs font-medium text-zinc-700'
const roles = Object.entries(CLOUD_ROLE_NAMES) as [CloudAgentRole, string][]
const initialDraft = () => ({ ...CLOUD_VENDOR_PRESETS[0], id: '', api_key: '' })

function readDraft(draft: CloudLlmProvider): CloudLlmProvider {
  const provider = { ...draft, name: draft.name.trim(), base_url: draft.base_url.trim().replace(/\/+$/, ''),
    api_key: draft.api_key.trim(), default_model: draft.default_model.trim() }
  let url: URL
  try { url = new URL(provider.base_url) } catch { throw new Error('请输入有效的 HTTPS Base URL。') }
  if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash) {
    throw new Error('Base URL 必须是无凭据、无查询参数的公网 HTTPS 地址。')
  }
  if (!provider.api_key || !provider.name) throw new Error('请填写服务商名称与 API Key。')
  return provider
}

export function CloudByokSettings() {
  const [state, setState] = useState(loadCloudLlmState)
  const [draft, setDraft] = useState(initialDraft)
  const [models, setModels] = useState<string[]>([])
  const [operation, setOperation] = useState('')
  const [notice, setNotice] = useState<{ text: string; error?: boolean }>()
  const [clearing, setClearing] = useState(false)
  const modelList = useId()

  useEffect(() => {
    const refresh = () => setState(loadCloudLlmState())
    window.addEventListener(cloudLlmUpdated, refresh)
    window.addEventListener('storage', refresh)
    return () => {
      window.removeEventListener(cloudLlmUpdated, refresh)
      window.removeEventListener('storage', refresh)
    }
  }, [])

  function persist(update: (current: CloudLlmState) => CloudLlmState, message: string) {
    try {
      saveCloudLlmState(update(loadCloudLlmState()))
      setNotice({ text: message })
      return true
    } catch {
      setNotice({ text: '当前浏览器无法保存模型配置。', error: true })
      return false
    }
  }

  function saveProvider(event: FormEvent) {
    event.preventDefault()
    try {
      const provider = readDraft(draft)
      if (!provider.default_model) throw new Error('请输入默认 Model ID。')
      const saved = persist(current => {
        const previous = current.providers.find(row => row.vendor === provider.vendor && row.name === provider.name && row.base_url === provider.base_url)
        const id = previous?.id ?? crypto.randomUUID()
        const providers = previous ? current.providers.map(row => row.id === id ? { ...provider, id } : row)
          : [...current.providers, { ...provider, id }]
        const default_provider_id = current.default_provider_id || id
        return { ...current, providers, default_provider_id,
          default_model: default_provider_id === id ? provider.default_model : current.default_model }
      }, '服务商已保存。')
      if (saved) { setDraft(initialDraft()); setModels([]) }
    } catch (error) {
      setNotice({ text: error instanceof Error ? error.message : '保存服务商失败。', error: true })
    }
  }

  async function checkProvider(provider: CloudLlmProvider, list = false) {
    setOperation(list ? 'models' : provider.id)
    setNotice(undefined)
    try {
      const target = cloudLlmTarget(readDraft(provider))
      if (list) {
        const result = await api.fetchCloudLlmModels(target)
        setModels(result.models)
        if (result.models.length) {
          setDraft(current => ({ ...current, default_model: result.models.includes(current.default_model) ? current.default_model : result.models[0] }))
          setNotice({ text: '模型列表已加载，可在 Model ID 中选择。' })
        } else setNotice({ text: '服务商未返回模型列表，可手动填写 Model ID。' })
      } else {
        const result = await api.testCloudLlm(target)
        setNotice({ text: result.ok ? provider.name + ' 连通性测试成功。' : provider.name + ' 连通性测试失败。', error: !result.ok })
      }
    } catch (error) {
      setNotice({ text: error instanceof Error ? error.message : '模型服务暂不可用。', error: true })
    } finally {
      setOperation('')
    }
  }

  function removeProvider(id: string) {
    persist(current => {
      const providers = current.providers.filter(row => row.id !== id)
      const fallback = providers.find(row => row.api_key) ?? providers[0]
      const routes = { ...current.roles }
      for (const [role] of roles) if (routes[role]?.provider_id === id) delete routes[role]
      return { providers, roles: routes,
        default_provider_id: current.default_provider_id === id ? fallback?.id ?? '' : current.default_provider_id,
        default_model: current.default_provider_id === id ? fallback?.default_model ?? '' : current.default_model,
      }
    }, '服务商已删除。')
  }

  const available = state.providers.filter(provider => provider.api_key)
  return (
    <section className={panelClass + ' overflow-hidden'} aria-labelledby="cloud-byok-title">
      <header className="space-y-2 border-b border-zinc-200 bg-slate-50 px-4 py-4 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="cloud-byok-title" className="flex items-center gap-2 text-sm font-semibold text-zinc-900">
            <KeyRound size={17} className="shrink-0 text-[#1D4ED8]" aria-hidden="true" />多模型与智能体配置（BYOK · 本地浏览器保存）
          </h2>
          <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs text-emerald-800">
            <ShieldCheck size={14} aria-hidden="true" />密钥仅存当前浏览器 · 服务端零存储
          </span>
        </div>
        <p className="text-xs leading-relaxed text-zinc-600">你的 API Key、持仓与对话均仅保存在当前浏览器的本地存储中；发起对话时仅通过 HTTPS 转发至你指定的模型接口，服务端不记录、不共享任何密钥。</p>
      </header>

      <div className="divide-y divide-zinc-200 px-4 sm:px-6">
        <div className="space-y-4 py-4">
          <h3 className="text-sm font-semibold text-zinc-900">模型服务商管理</h3>
          {state.providers.length > 0 && <ul className="divide-y divide-zinc-200 rounded-lg border border-zinc-200">
            {state.providers.map(provider => <li key={provider.id} className="flex flex-wrap items-center justify-between gap-3 px-3 py-3">
              <div className="min-w-0 flex-1 text-xs">
                <p className="break-words font-semibold text-zinc-900">{provider.name}</p>
                <p className="font-num mt-1 break-all text-zinc-600">{provider.base_url} · {provider.default_model}</p>
                <p className="font-num mt-1 text-zinc-600">{provider.api_key
                  ? '***' + (provider.api_key.length > 4 ? provider.api_key.slice(-4) : '') : '密钥已清除'}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                <button type="button" className={secondaryButton} disabled={Boolean(operation) || !provider.api_key}
                  onClick={() => void checkProvider(provider)}>{operation === provider.id ? '测试中…' : '测试连通性'}</button>
                <button type="button" className={secondaryButton} disabled={Boolean(operation)}
                  onClick={() => removeProvider(provider.id)}>删除</button>
              </div>
            </li>)}
          </ul>}
          <form onSubmit={saveProvider} className="space-y-3 rounded-lg border border-zinc-200 p-3 sm:p-4">
            <h4 className="text-sm font-medium text-zinc-900">接入新模型服务商</h4>
            <fieldset disabled={Boolean(operation)} className="grid min-w-0 gap-3 sm:grid-cols-2">
              <label className={fieldLabel}>服务商预设
                <span><select className={selectClass} value={draft.vendor} onChange={event => {
                  const preset = CLOUD_VENDOR_PRESETS.find(item => item.vendor === event.target.value)
                  if (preset) setDraft({ ...preset, id: '', api_key: '' })
                  setModels([])
                }}>{CLOUD_VENDOR_PRESETS.map(preset => <option key={preset.vendor} value={preset.vendor}>{preset.name}</option>)}</select></span>
              </label>
              <label className={fieldLabel}>显示名称
                <input required className={fieldClass} maxLength={64} value={draft.name}
                  onChange={event => setDraft({ ...draft, name: event.target.value })} />
              </label>
              <label className={fieldLabel}>Base URL
                <input required type="url" className={fieldClass + ' font-num'} maxLength={2048} value={draft.base_url}
                  onChange={event => { setDraft({ ...draft, base_url: event.target.value }); setModels([]) }} />
              </label>
              <label className={fieldLabel}>API Key
                <input required type="password" autoComplete="new-password" className={fieldClass + ' font-num'} maxLength={4096}
                  value={draft.api_key} onChange={event => { setDraft({ ...draft, api_key: event.target.value }); setModels([]) }} />
              </label>
              <label className={fieldLabel}>默认 Model ID
                <input required className={fieldClass + ' font-num'} list={models.length ? modelList : undefined} maxLength={128}
                  value={draft.default_model} onChange={event => setDraft({ ...draft, default_model: event.target.value })} />
                <datalist id={modelList}>{models.map(model => <option key={model} value={model} />)}</datalist>
              </label>
              <div className="flex flex-wrap items-end justify-end gap-2">
                <button type="button" className={secondaryButton} disabled={!draft.api_key.trim() || !draft.base_url.trim()}
                  onClick={() => void checkProvider(draft, true)}>{operation === 'models' ? '拉取中…' : '拉取模型'}</button>
                <button type="submit" className={primaryButton}>保存服务商</button>
              </div>
            </fieldset>
          </form>
        </div>
        <div className="space-y-3 py-4">
          <h3 className="text-sm font-semibold text-zinc-900">多智能体独立模型路由</h3>
          <label className={fieldLabel + ' block max-w-sm'}>默认服务商
            <span><select className={selectClass} value={available.some(row => row.id === state.default_provider_id) ? state.default_provider_id : available[0]?.id ?? ''}
              disabled={!available.length} onChange={event => {
                const provider = available.find(row => row.id === event.target.value)
                if (provider) persist(current => ({ ...current, default_provider_id: provider.id, default_model: provider.default_model }), '默认路由已生效。')
              }}>
              {!available.length && <option value="">请先保存服务商</option>}
              {available.map(provider => <option key={provider.id} value={provider.id}>{provider.name}</option>)}
            </select></span>
          </label>
          <div className="divide-y divide-zinc-200 rounded-lg border border-zinc-200">
            {roles.map(([role, name]) => <CloudRoleRoute key={role + ':' + JSON.stringify(state.roles[role] ?? {})}
              name={name} route={state.roles[role]} providers={available} onApply={route => persist(current => {
                const next = { ...current.roles }
                if (route.provider_id) next[role] = route
                else delete next[role]
                return { ...current, roles: next }
              }, name + '的模型路由已生效。')} />)}
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 py-4">
          <p className={notice?.error ? 'text-xs text-red-700' : 'text-xs text-zinc-600'} role={notice?.error ? 'alert' : 'status'}>
            {notice?.text}
          </p>
          <button type="button" className={secondaryButton + ' text-red-700'} disabled={Boolean(operation) || !available.length}
            onClick={() => setClearing(true)}>清除本机已存 API 密钥</button>
        </div>
      </div>
      {clearing && <WorkbenchDialog title="清除本机已存 API 密钥" onClose={() => setClearing(false)}>
        <p className="text-sm text-zinc-700">清除后，需重新输入 API Key 才能使用模型。</p>
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          <button type="button" className={secondaryButton} onClick={() => setClearing(false)}>取消</button>
          <button type="button" className={primaryButton} onClick={() => {
            try {
              clearCloudLlmKeys()
              setDraft(initialDraft())
              setModels([])
              setNotice({ text: '本机已存 API 密钥已清除。' })
            } catch { setNotice({ text: '无法清除本机密钥。', error: true }) }
            setClearing(false)
          }}>清除密钥</button>
        </div>
      </WorkbenchDialog>}
    </section>
  )
}

function CloudRoleRoute({ name, route, providers, onApply }: {
  name: string
  route?: { provider_id: string; model: string }
  providers: CloudLlmProvider[]
  onApply: (route: { provider_id: string; model: string }) => void
}) {
  const [providerId, setProviderId] = useState(route?.provider_id ?? '')
  const [model, setModel] = useState(route?.model ?? '')
  const provider = providers.find(row => row.id === providerId)
  return (
    <form className="grid gap-2 px-3 py-3 sm:grid-cols-[minmax(7rem,1fr)_minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-center"
      onSubmit={event => { event.preventDefault(); onApply({ provider_id: provider?.id ?? '', model: model.trim() }) }}>
      <p className="text-xs font-semibold text-zinc-900">{name}</p>
      <span className="min-w-0"><select aria-label={name + '服务商'} className={selectClass} value={provider?.id ?? ''} disabled={!providers.length}
        onChange={event => { setProviderId(event.target.value); setModel('') }}>
        <option value="">使用默认路由</option>
        {providers.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></span>
      <input aria-label={name + ' Model ID'} className={fieldClass + ' font-num'} value={provider ? model : ''} disabled={!provider} maxLength={128}
        placeholder={provider?.default_model || '默认 Model ID'} onChange={event => setModel(event.target.value)} />
      <button type="submit" className={secondaryButton} disabled={!providers.length}>应用</button>
    </form>
  )
}
