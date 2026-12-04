import { useEffect, useState, type FormEvent } from 'react'
import { Save, Shield, Database, Bell, RefreshCw, Radio, Server } from 'lucide-react'
import { api, isCloudMode, type AgentTeamsAgent, type AgentTeamsProvider, type AgentTeamsStatus, type ExecutionStatus, type GuardianAccount, type GuardianTodayResponse } from '../api/client'
import { CloudByokSettings } from '../components/CloudByokSettings'
import { useToast } from '../components/Toast'
import { WorkbenchDialog } from '../components/WorkbenchDialog'
import { fieldClass, panelClass, primaryButton, secondaryButton, selectClass, tabClass } from '../components/workbenchStyles'
import { coverageSummary, humanizeStatusText, monitorHostLabel, quoteFreshness } from '../humanize'

const riskPercentages = [
  { key: 'max_single_position_pct', label: '单只股票仓位上限', min: 5, max: 50 },
  { key: 'max_total_position_pct', label: '账户总仓位上限', min: 20, max: 100 },
  { key: 'min_cash_reserve_pct', label: '最低现金保留比例', min: 0, max: 50 },
  { key: 'max_daily_drawdown_pct', label: '单日最大回撤比例', min: 0, max: 100 },
] as const

type RiskPercentage = typeof riskPercentages[number]['key']

const settingsTabs = [
  ['agents', '模型与智能体'],
  ['risk', '风控与行情'],
  ['execution', '实盘与诊断'],
] as const
type SettingsTab = typeof settingsTabs[number][0]
type SettingsSaveScope = Exclude<SettingsTab, 'execution'>

export function SettingsPage({ today, todayError, health, execution, onSaved, onExecutionChanged }: {
  today?: GuardianTodayResponse
  todayError?: string
  health?: 'checking' | 'online' | 'offline'
  execution?: ExecutionStatus | null
  onSaved: () => void
  onExecutionChanged: () => void
}) {
  const { showToast } = useToast()
  const [tab, setTab] = useState<SettingsTab>('agents')
  const [form, setForm] = useState<any>({
    llm_provider: 'deepseek',
    llm_base_url: 'https://api.deepseek.com/v1',
    llm_api_key: '',
    llm_fast_model: 'deepseek-chat',
    llm_reasoning_model: 'deepseek-reasoner',
    primary_data_source: 'akshare',
    tushare_token: '',
    max_single_position_pct: 0.2,
    max_total_position_pct: 0.8,
    max_daily_drawdown_pct: 0.05,
    min_cash_reserve_pct: 0.15,
    block_st_stocks: true,
    webhook_type: 'feishu',
    webhook_url: '',
    monitor_enabled: true,
    briefing_enabled: true,
    qmt_enabled: false,
    qmt_gateway_url: '',
  })
  const [models, setModels] = useState<string[]>(['deepseek-chat', 'deepseek-reasoner'])
  const [modelSource, setModelSource] = useState<string>('default')
  const [loadingModels, setLoadingModels] = useState(false)
  const [customModelMode, setCustomModelMode] = useState(false)
  const [savingScope, setSavingScope] = useState<SettingsSaveScope>()
  const saving = savingScope !== undefined
  const [loaded, setLoaded] = useState(false)
  const [testing, setTesting] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [percentageEdits, setPercentageEdits] = useState<Partial<Record<RiskPercentage, string>>>({})
  const [executionStatus, setExecutionStatus] = useState(execution ?? undefined)
  const legacyEnabled = loaded ? Boolean(form.qmt_enabled) : undefined
  const unknownCount = executionStatus?.unresolved_unknown_count ?? 0
  const executionAlert = Boolean(executionStatus?.is_halted || unknownCount)
  const pinExecution = Boolean(legacyEnabled || executionAlert)

  useEffect(() => {
    if (execution) {
      setExecutionStatus(execution)
      return
    }
    const request = new AbortController()
    api.getExecutionStatus(undefined, request.signal).then(status => {
      if (!request.signal.aborted) setExecutionStatus(status)
    }).catch(() => {})
    return () => request.abort()
  }, [execution])

  async function refreshExecution() {
    setExecutionStatus(await api.getExecutionStatus())
  }

  const fetchModels = async () => {
    setLoadingModels(true)
    try {
      const res = await api.getLlmModels()
      if (res.models?.length) {
        setModels(res.models)
        setModelSource(res.source || 'default')
      }
    } catch (error) {
      showToast(error instanceof Error ? error.message : '读取可用模型失败', 'error')
    } finally {
      setLoadingModels(false)
    }
  }

  useEffect(() => {
    api.getSettings().then((data) => {
      setForm((previous: Record<string, unknown>) => ({ ...previous, ...data }))
      setLoaded(true)
      if (!isCloudMode) void fetchModels()
    }).catch((error) => {
      showToast(error instanceof Error ? error.message : '读取配置失败', 'error')
    })
  }, [])

  const handleSave = async (scope: SettingsSaveScope) => {
    const percentages: Record<RiskPercentage, number> = {
      max_single_position_pct: form.max_single_position_pct,
      max_total_position_pct: form.max_total_position_pct,
      min_cash_reserve_pct: form.min_cash_reserve_pct,
      max_daily_drawdown_pct: form.max_daily_drawdown_pct,
    }
    if (scope === 'risk') {
      for (const { key, label, min, max } of riskPercentages) {
        const input = percentageEdits[key]
        if (input == null) continue
        const value = Number(input)
        if (!input || !Number.isInteger(value) || value < min || value > max) {
          showToast(`请为${label}输入 ${min}% 至 ${max}% 的整数。`, 'error')
          document.getElementById(key)?.focus()
          return
        }
        percentages[key] = value / 100
      }
    }
    setSavingScope(scope)
    try {
      if (scope === 'agents') {
        setMsg(null)
        await api.updateSettings({
          llm_provider: form.llm_provider, llm_base_url: form.llm_base_url, llm_api_key: form.llm_api_key,
          llm_fast_model: form.llm_fast_model, llm_reasoning_model: form.llm_reasoning_model,
        })
        showToast('离线回退模型已保存并立即生效', 'success')
        await fetchModels()
      } else {
        await api.updateSettings({
          primary_data_source: form.primary_data_source, tushare_token: form.tushare_token,
          ...percentages, block_st_stocks: form.block_st_stocks,
          webhook_type: form.webhook_type, webhook_url: form.webhook_url,
          monitor_enabled: form.monitor_enabled, briefing_enabled: form.briefing_enabled,
        })
        setForm((previous: Record<string, unknown>) => ({ ...previous, ...percentages }))
        setPercentageEdits({})
        showToast('风控与行情设置已保存并立即生效', 'success')
        onSaved()
      }
    } catch (e: any) {
      showToast(`保存失败：${e.message}`, 'error')
    } finally {
      setSavingScope(undefined)
    }
  }

  const handleTestLlm = async () => {
    setTesting(true)
    setMsg(null)
    try {
      const res = await api.testLlm({
        llm_base_url: form.llm_base_url, llm_api_key: form.llm_api_key,
        llm_fast_model: form.llm_fast_model, llm_reasoning_model: form.llm_reasoning_model,
      })
      setMsg(`连通性测试成功（${res.model}）：${res.reply}`)
    } catch (e: any) {
      setMsg(`连通性测试失败：${e.message}`)
    } finally {
      setTesting(false)
    }
  }

  // Ensure currently saved model values always appear in the select options
  const fastOptions = Array.from(new Set([...models, form.llm_fast_model].filter(Boolean)))
  const reasonOptions = Array.from(new Set([...models, form.llm_reasoning_model].filter(Boolean)))
  return (
    <div className="max-w-4xl space-y-5">
      <h1 className="text-xl font-semibold tracking-tight text-zinc-900">系统设置</h1>
      <div role="tablist" aria-label="系统设置分类" className="flex flex-wrap gap-1 border-b border-zinc-200">
        {settingsTabs.map(([id, label], index) => (
          <button key={id} id={`settings-tab-${id}`} type="button" role="tab" aria-selected={tab === id}
            aria-controls={`settings-panel-${id}`} tabIndex={tab === id ? 0 : -1} className={tabClass(tab === id)}
            onClick={() => setTab(id)} onKeyDown={event => {
              const last = settingsTabs.length - 1
              const next = event.key === 'ArrowRight' ? (index + 1) % settingsTabs.length
                : event.key === 'ArrowLeft' ? (index + last) % settingsTabs.length
                  : event.key === 'Home' ? 0 : event.key === 'End' ? last : undefined
              if (next === undefined) return
              event.preventDefault()
              const nextTab = settingsTabs[next][0]
              setTab(nextTab)
              document.getElementById(`settings-tab-${nextTab}`)?.focus()
            }}>
            {label}
            {id === 'execution' && pinExecution && <>
              <span aria-hidden="true" className="ml-1.5 inline-flex size-2 rounded-full bg-amber-500 align-middle" />
              <span className="sr-only">（实盘状态需关注）</span>
            </>}
          </button>
        ))}
      </div>
      {executionAlert && <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2">
        <p role="alert" className="text-sm text-amber-950">
          {executionStatus?.is_halted && '实盘执行已熔断。'}
          {unknownCount > 0 && <>有 <strong className="font-num">{unknownCount}</strong> 笔委托状态待核对。</>}
        </p>
        <button type="button" className={secondaryButton} onClick={() => {
          setTab('execution')
          document.getElementById('settings-tab-execution')?.focus()
        }}>前往实盘熔断与状态</button>
      </div>}

      <div id="settings-panel-agents" role="tabpanel" aria-labelledby="settings-tab-agents" tabIndex={0} hidden={tab !== 'agents'} className="space-y-5">
        {isCloudMode ? <CloudByokSettings /> : <>
        <AgentTeamsSettings />
        <details className={panelClass}>
          <summary className="cursor-pointer rounded-xl p-4 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-[#1D4ED8]">高级：本地离线任务回退模型（盘后简报与选股辅助）</summary>
          <div className="space-y-4 px-4 pb-4">
            <div className="flex flex-wrap items-center justify-end gap-2">
              <button
                onClick={fetchModels}
                disabled={loadingModels}
                className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loadingModels ? 'animate-spin' : ''}`} />
                拉取可用模型 {modelSource === 'live' ? <span className="font-num">({models.length} 个实时)</span> : '(默认)'}
              </button>
              <button
                onClick={handleTestLlm}
                disabled={!loaded || testing || saving}
                className="rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
              >
                {testing ? '测试中…' : '测试连通性'}
              </button>
              <button type="button" onClick={() => void handleSave('agents')} disabled={!loaded || saving || testing} className={primaryButton}>
                <Save className="h-4 w-4" aria-hidden="true" />
                {savingScope === 'agents' ? '保存中…' : '保存离线回退模型'}
              </button>
            </div>
            <p className="text-xs text-zinc-600">连通性测试使用当前模型字段。点击「保存离线回退模型」后配置生效。</p>
            {msg && <p role="status" className="break-all rounded-lg border border-zinc-200 bg-slate-50 px-3 py-2 text-sm">{msg}</p>}

            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div>
                <label htmlFor="llm-base-url" className="block text-xs font-medium text-zinc-600">API Base URL</label>
                <input
                  id="llm-base-url"
                  value={form.llm_base_url || ''}
                  onChange={(e) => setForm({ ...form, llm_base_url: e.target.value })}
                  className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
                />
              </div>
              <div>
                <label htmlFor="llm-api-key" className="block text-xs font-medium text-zinc-600">API Key</label>
                <input
                  id="llm-api-key"
                  type="password"
                  value={form.llm_api_key || ''}
                  onChange={(e) => setForm({ ...form, llm_api_key: e.target.value })}
                  placeholder="sk-xxxxxxxxxxxxxxxx"
                  className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
                />
              </div>
              <div>
                <div className="flex items-center justify-between">
                  <label htmlFor="llm-fast-model" className="block text-xs font-medium text-zinc-600">快速分析模型（分析师 / 初筛）</label>
                  <button
                    type="button"
                    onClick={() => setCustomModelMode(!customModelMode)}
                    className="text-[11px] text-[#1D4ED8] hover:underline"
                  >
                    {customModelMode ? '切回下拉选择' : '手动输入模型ID'}
                  </button>
                </div>
                {customModelMode ? (
                  <input
                    id="llm-fast-model"
                    value={form.llm_fast_model || ''}
                    onChange={(e) => setForm({ ...form, llm_fast_model: e.target.value })}
                    className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
                  />
                ) : (
                  <select
                    id="llm-fast-model"
                    value={form.llm_fast_model || ''}
                    onChange={(e) => setForm({ ...form, llm_fast_model: e.target.value })}
                    className="font-num mt-1 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
                  >
                    {fastOptions.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                )}
              </div>
              <div>
                <label htmlFor="llm-reasoning-model" className="block text-xs font-medium text-zinc-600">深度推理模型（PM终审 / 策略诊断）</label>
                {customModelMode ? (
                  <input
                    id="llm-reasoning-model"
                    value={form.llm_reasoning_model || ''}
                    onChange={(e) => setForm({ ...form, llm_reasoning_model: e.target.value })}
                    className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
                  />
                ) : (
                  <select
                    id="llm-reasoning-model"
                    value={form.llm_reasoning_model || ''}
                    onChange={(e) => setForm({ ...form, llm_reasoning_model: e.target.value })}
                    className="font-num mt-1 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
                  >
                    {reasonOptions.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                )}
              </div>
            </div>
          </div>
        </details>
        </>}
      </div>

      <div id="settings-panel-risk" role="tabpanel" aria-labelledby="settings-tab-risk" tabIndex={0} hidden={tab !== 'risk'} className="space-y-5">
        <div className="flex justify-end">
          <button type="button" onClick={() => void handleSave('risk')} disabled={!loaded || saving} className={primaryButton}>
            <Save className="h-4 w-4" aria-hidden="true" />
            {savingScope === 'risk' ? '保存中…' : '保存风控与行情设置'}
          </button>
        </div>

        {/* Hard Risk Controls */}
        <div className="rounded-xl border border-zinc-200 bg-white p-5">
          <div className="mb-4 flex items-center gap-2 text-sm font-semibold text-zinc-900">
            <Shield className="h-4 w-4 text-[#1D4ED8]" />
            仓位与风险限制
          </div>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            {riskPercentages.map(({ key, label, min, max }) => <label key={key} className="block text-xs font-medium text-zinc-600">
              {label} <span className="font-num text-zinc-500">（{min}%–{max}%）</span>
              <span className="relative mt-1 block">
                <input id={key} type="number" step="1" min={min} max={max} value={percentageEdits[key] ?? Math.round(form[key] * 100)}
                  disabled={!loaded || saving} onChange={event => setPercentageEdits(previous => ({ ...previous, [key]: event.target.value }))}
                  className="font-num w-full appearance-none rounded-lg border border-zinc-200 px-3 py-2 pr-9 text-sm outline-none focus:border-[#1D4ED8] [&::-webkit-inner-spin-button]:appearance-none" />
                <span aria-hidden="true" className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-sm text-zinc-500">%</span>
              </span>
            </label>)}
            <div className="flex items-center gap-2 pt-5">
              <input
                id="blockSt"
                type="checkbox"
                checked={Boolean(form.block_st_stocks)}
                onChange={(e) => setForm({ ...form, block_st_stocks: e.target.checked })}
                className="h-4 w-4 accent-[#1D4ED8]"
              />
              <label htmlFor="blockSt" className="text-xs font-medium text-zinc-700">
                禁止买入 ST / *ST / 退市风险股
              </label>
            </div>
          </div>
        </div>

        <section className="rounded-xl border border-zinc-200 bg-white p-5">
          <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold">
            <Radio size={16} strokeWidth={1.5} className="text-[#1D4ED8]" aria-hidden="true" /> 自动化与定时任务
          </h2>
          <div className="divide-y divide-zinc-200">
            <SettingSwitch label="盘中自动盯盘" description={isCloudMode ? '工作台打开且可见时，每 15 秒检查一次已启用的盯盘规则。' : 'A 股交易时段每 15 秒巡检一次条件单和自选异动。'}
              checked={Boolean(form.monitor_enabled)} disabled={!loaded || saving} onChange={(monitor_enabled) => setForm({ ...form, monitor_enabled })} />
            {!isCloudMode && <SettingSwitch label="自动生成早报与晚报" description="工作日北京时间 08:45 生成早报，15:40 生成晚报。"
              checked={Boolean(form.briefing_enabled)} disabled={!loaded || saving} onChange={(briefing_enabled) => setForm({ ...form, briefing_enabled })} />}
          </div>
        </section>

        {/* Data Sources & Webhook */}
        {!isCloudMode && <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
          <div className="rounded-xl border border-zinc-200 bg-white p-5">
            <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-zinc-900">
              <Database className="h-4 w-4 text-[#1D4ED8]" />
              A 股数据源（默认免费）
            </div>
            <p className="text-xs text-zinc-500">
              默认启用 <strong>AKShare + BaoStock 免费双源</strong>（带本地缓存）。若未来购买了 Tushare Pro 积分，可在此填入 Token。
            </p>
            <label className="mt-3 block text-xs font-medium text-zinc-600">主数据源
              <select className={selectClass} value={form.primary_data_source} disabled={!loaded || saving}
                onChange={event => setForm({ ...form, primary_data_source: event.target.value })}>
                <option value="akshare">AKShare</option>
                <option value="baostock">BaoStock</option>
                <option value="tushare">Tushare Pro</option>
              </select>
            </label>
            <div className="mt-3">
              <label className="block text-xs font-medium text-zinc-600">Tushare Token（可选，留空免费运行）</label>
              <input
                type="password"
                value={form.tushare_token || ''}
                onChange={(e) => setForm({ ...form, tushare_token: e.target.value })}
                placeholder="留空即使用完全免费的 AKShare + BaoStock"
                className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
              />
            </div>
          </div>

          <div className="rounded-xl border border-zinc-200 bg-white p-5">
            <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-zinc-900">
              <Bell className="h-4 w-4 text-[#1D4ED8]" />
              每日盘后复盘推送（可选）
            </div>
            <div className="space-y-3">
              <div>
                <label htmlFor="webhook-type" className="block text-xs font-medium text-zinc-600">推送渠道</label>
                <select
                  id="webhook-type"
                  value={form.webhook_type || 'feishu'}
                  onChange={(e) => setForm({ ...form, webhook_type: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
                >
                  <option value="feishu">飞书机器人 Webhook</option>
                  <option value="wecom">企业微信机器人 Webhook</option>
                  <option value="generic">通用 JSON Webhook</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-zinc-600">Webhook URL</label>
                <input
                  value={form.webhook_url || ''}
                  onChange={(e) => setForm({ ...form, webhook_url: e.target.value })}
                  placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..."
                  className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
                />
              </div>
            </div>
          </div>
        </div>}
      </div>
      <div id="settings-panel-execution" role="tabpanel" aria-labelledby="settings-tab-execution" tabIndex={0} hidden={tab !== 'execution'} className="space-y-5">
        {isCloudMode ? <section className={panelClass + ' space-y-3 p-5'}>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-900">
            <Server size={17} className="text-[#1D4ED8]" aria-hidden="true" />云端只读/手工账本说明
          </h2>
          <p className="text-sm text-zinc-600">云端工作台提供只读行情、当前浏览器的手工持仓账本与模拟交易沙盒。miniQMT 券商实盘委托需要本地桌面部署。</p>
          <p role="status" className={health === 'online' ? 'text-xs font-medium text-emerald-800' : 'text-xs font-medium text-zinc-600'}>
            {health === 'online' ? 'Cloudflare 边缘服务已连接' : health === 'offline' ? 'Cloudflare 边缘服务暂不可用' : '正在检查 Cloudflare 边缘服务'}
          </p>
        </section> : <>
          <ExecutionPanel legacyEnabled={legacyEnabled} status={executionStatus} onRefresh={refreshExecution} onChanged={onExecutionChanged} />
          <SystemDiagnostics today={today} todayError={todayError} health={health} />
        </>}
      </div>
    </div>
  )
}

function ExecutionPanel({ legacyEnabled, status, onRefresh, onChanged }: {
  legacyEnabled?: boolean
  status?: ExecutionStatus
  onRefresh: () => Promise<void>
  onChanged: () => void
}) {
  const { showToast } = useToast()
  const [accounts, setAccounts] = useState<GuardianAccount[]>([])
  const [cancelAccount, setCancelAccount] = useState<number>()
  const [dialog, setDialog] = useState<{ kind: 'resume'; scope: number | null } | { kind: 'cancel'; scope: number }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [feedback, setFeedback] = useState('')
  const [acknowledged, setAcknowledged] = useState(false)

  async function refresh() {
    try {
      await onRefresh()
    } catch (failure) {
      setError(failure instanceof Error ? humanizeStatusText(failure.message) : '执行状态读取失败。')
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    api.getGuardianAccounts(controller.signal).then(rows => {
      if (controller.signal.aborted) return
      const broker = rows.filter(row => row.mode === 'QMT_LIVE' || row.mode === 'QMT_SIM')
      setAccounts(broker)
      setCancelAccount(broker[0]?.id)
    }).catch(() => {})
    return () => controller.abort()
  }, [])

  async function execute() {
    if (busy) return
    setBusy(true)
    setError('')
    setFeedback('')
    try {
      if (dialog?.kind === 'cancel') {
        const result = await api.cancelOpenOrders({ account_id: dialog.scope, confirm_cancel: true })
        setFeedback(`已请求撤单 ${result.requested.length} 笔，失败 ${result.failed.length} 笔。${result.failed.map(item => ` ${item.broker_order_id} · ${humanizeStatusText(item.error)}`).join('')}`)
      } else if (dialog?.kind === 'resume') {
        await api.resumeExecution({ account_id: dialog.scope ?? undefined, acknowledge_unresolved: acknowledged })
        showToast('已恢复该范围的执行权限。', 'success')
      } else {
        await api.haltExecution({ reason: '用户在系统设置中触发一键熔断' })
        showToast('全局熔断已保存。', 'success')
      }
      setDialog(undefined)
      onChanged()
      await refresh()
    } catch (failure) {
      setError(failure instanceof Error ? humanizeStatusText(failure.message) : '执行操作失败。')
    } finally {
      setBusy(false)
    }
  }

  const accountName = (id: number | null) => id == null ? '全局' : accounts.find(row => row.id === id)?.name ?? `账户 ${id}`
  const unknown = status?.unresolved_unknown_count ?? 0
  const halts = status?.halts.filter(halt => halt.is_halted) ?? []

  return <section className={`${panelClass} space-y-3 p-4 sm:p-5`} aria-labelledby="live-execution-title">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div>
        <h2 id="live-execution-title" className="flex items-center gap-2 font-semibold"><Server size={16} className="text-[#1D4ED8]" aria-hidden="true" /> 实盘授权与熔断</h2>
        {legacyEnabled && <p className="mt-1 text-sm text-zinc-600">旧版 miniQMT 开关已开启。实盘委托以账户和委托授权为准。</p>}
      </div>
      <button className={secondaryButton} disabled={busy} onClick={() => { setError(''); void refresh() }}>刷新执行状态</button>
    </div>
    <p className="text-sm">执行状态 <strong className={status?.is_halted ? 'text-amber-900' : 'text-zinc-700'}>{status ? status.is_halted ? '已暂停' : '当前无熔断' : '待核对'}</strong></p>
    {unknown > 0 && <p role="alert" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-950">有 <strong className="font-num">{unknown}</strong> 笔委托状态待核对，请在券商端核实委托与成交。</p>}
    {error && !dialog && <p role="alert" className="break-words text-sm text-amber-900">{error}</p>}
    {feedback && <p role="status" className="font-num break-all text-sm">{feedback}</p>}
    <div className="flex flex-wrap items-center gap-2">
      <button disabled={busy || halts.some(halt => halt.account_id == null)} onClick={() => void execute()}
        className={`${secondaryButton} border-red-300 text-red-700 hover:bg-red-50 hover:text-red-800`}>一键熔断</button>
      {halts.map(halt => <button key={halt.id} disabled={busy} className={secondaryButton}
        title={humanizeStatusText(halt.reason)} onClick={() => { setError(''); setAcknowledged(false); setDialog({ kind: 'resume', scope: halt.account_id }) }}>
        恢复执行 <span className="font-num">{accountName(halt.account_id)}</span>
      </button>)}
    </div>
    <div className="flex flex-wrap items-end gap-2 border-t border-zinc-200 pt-3">
      <label className="min-w-0 text-xs font-medium text-zinc-600">撤单账户
        <select aria-label="撤单账户" className={selectClass} value={cancelAccount ?? ''} disabled={busy || accounts.length === 0}
          onChange={event => setCancelAccount(Number(event.target.value))}>
          {accounts.length === 0 && <option value="">暂无 QMT 账户</option>}
          {accounts.map(account => <option key={account.id} value={account.id}>{account.name} · {account.mode === 'QMT_LIVE' ? '实盘' : '仿真'}</option>)}
        </select>
      </label>
      <button className={secondaryButton} disabled={busy || cancelAccount == null} onClick={() => {
        if (cancelAccount == null) return
        setError('')
        setDialog({ kind: 'cancel', scope: cancelAccount })
      }}>确认撤挂单</button>
    </div>
    {dialog && <WorkbenchDialog title={dialog.kind === 'cancel' ? '确认撤挂单' : '恢复执行'} busy={busy} error={error} onClose={() => { setDialog(undefined); setError('') }}>
      <p className="text-sm text-zinc-700">
        {dialog.kind === 'cancel' ? <>向 <strong>{accountName(dialog.scope)}</strong> 的券商通道请求撤销可撤挂单。</>
          : <>为 <strong>{accountName(dialog.scope)}</strong> 恢复执行权限，后续委托仍须通过权限与风险检查。</>}
      </p>
      {dialog.kind === 'resume' && <label className="mt-3 flex items-start gap-2 text-sm">
        <input type="checkbox" checked={acknowledged} onChange={event => setAcknowledged(event.target.checked)} /> 若有未决委托，我已在券商端核对并确认恢复
      </label>}
      <div className="mt-4 flex flex-wrap justify-end gap-2">
        <button className={secondaryButton} disabled={busy} onClick={() => { setDialog(undefined); setError('') }}>返回</button>
        <button className={primaryButton} disabled={busy || (dialog.kind === 'resume' && unknown > 0 && !acknowledged)} onClick={() => void execute()}>
          {dialog.kind === 'cancel' ? '提交撤单请求' : '确认恢复'}
        </button>
      </div>
    </WorkbenchDialog>}
  </section>
}

const vendorChoices = [
  ['deepseek', 'DeepSeek'], ['openai', 'OpenAI / 兼容接口'], ['claude', 'Claude (Anthropic)'],
  ['qwen', '阿里百炼 (Qwen)'], ['gemini', 'Gemini'], ['moonshot', 'Moonshot (Kimi)'],
  ['zhipuai', '智谱 (GLM)'], ['minimax', 'MiniMax'], ['ollama', 'Ollama 本地'],
] as const

const providerPattern = '[A-Za-z0-9][A-Za-z0-9._\\-]{0,63}'
const agentPattern = '[a-z0-9][a-z0-9\\-]{0,62}'
const modelPattern = '[A-Za-z0-9._:\\/@\\-]{1,128}'
const agentFieldLabel = 'block min-w-0 text-xs font-medium text-zinc-700'

type AgentTeamsNotice = { text: string; error?: boolean }

function AgentTeamsFeedback({ notice }: { notice?: AgentTeamsNotice }) {
  if (!notice) return null
  return <p role={notice.error ? 'alert' : 'status'} className={notice.error ? 'text-sm text-red-700' : 'text-sm text-zinc-700'}>
    {notice.text}
  </p>
}

function AgentTeamsSettings() {
  const [status, setStatus] = useState<AgentTeamsStatus>()
  const [loading, setLoading] = useState(true)
  const [readError, setReadError] = useState('')
  const [addProvider, setAddProvider] = useState(false)
  const [addWorker, setAddWorker] = useState(false)
  const [saving, setSaving] = useState(false)
  const [creating, setCreating] = useState(false)
  const [workerError, setWorkerError] = useState('')
  const [notice, setNotice] = useState<AgentTeamsNotice>()

  async function refresh(signal?: AbortSignal) {
    setLoading(true)
    setReadError('')
    try {
      const result = await api.getAgentTeamsStatus(signal)
      if (!signal?.aborted) setStatus(result)
    } catch (error) {
      if (!signal?.aborted) setReadError(error instanceof Error ? error.message : '无法读取 AgentTeams 状态。')
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    void refresh(controller.signal)
    return () => controller.abort()
  }, [])

  async function saveProvider(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const model = String(form.get('model')).trim()
    const vendor = String(form.get('type'))
    setSaving(true)
    setNotice(undefined)
    try {
      const result = await api.saveAgentTeamsProvider({
        name: String(form.get('name')).trim(), type: vendor === 'ollama' ? 'openai' : vendor, protocol: 'openai/v1',
        api_key: String(form.get('api_key')) || undefined,
        base_url: String(form.get('base_url')).trim() || (vendor === 'ollama' ? 'http://host.docker.internal:11434/v1' : undefined),
        ...(model ? { verify_model: model, model_mapping: { [model]: model } } : {}),
      })
      const verification = result.verification
      setNotice({ text: verification ? '服务商已保存。' + verification.message : '服务商已保存。', error: verification?.ok === false })
      setAddProvider(false)
      await refresh()
    } catch (error) {
      setNotice({ text: error instanceof Error ? error.message : '保存服务商失败。', error: true })
    } finally {
      setSaving(false)
    }
  }

  async function createWorker(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setCreating(true)
    setWorkerError('')
    try {
      const result = await api.createAgentTeamsWorker({
        name: String(form.get('name')).trim(), identity: String(form.get('identity')).trim(),
        runtime: String(form.get('runtime')), model: String(form.get('model')).trim(),
        model_provider: String(form.get('provider')) || undefined,
        soul_text: String(form.get('soul')).trim() || undefined, bind_makemoney_mcp: form.has('mcp'),
      })
      setAddWorker(false)
      setNotice({ text: ['Worker 创建已提交。', ...result.notes].join(' ') })
      await refresh()
    } catch (error) {
      setWorkerError(error instanceof Error ? error.message : '创建 Worker 失败。')
    } finally {
      setCreating(false)
    }
  }

  const connected = status?.connected && !readError
  const providers = status?.providers ?? []

  return <section className={panelClass} aria-labelledby="agentteams-settings-title">
    <div className="flex flex-wrap items-start justify-between gap-3 border-b border-zinc-200 px-4 py-4 sm:px-5">
      <div className="space-y-2">
        <h2 id="agentteams-settings-title" className="flex items-center gap-2 text-base font-semibold text-zinc-900">
          <Server size={17} className="shrink-0 text-[#1D4ED8]" aria-hidden="true" />AgentTeams 多智能体与多模型路由
        </h2>
        <span role="status" className={'inline-flex rounded-full px-2.5 py-1 text-xs font-medium ' +
          (connected ? 'bg-emerald-50 text-emerald-800' : 'bg-slate-100 text-slate-700')}>
          {loading && !status ? '正在检查连接…' : connected ? 'AgentTeams 已连接' : 'AgentTeams 未连接'}
        </span>
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={secondaryButton} disabled={loading || creating || saving} onClick={() => void refresh()}>
          <RefreshCw size={14} aria-hidden="true" />{loading ? '刷新中…' : '刷新状态'}
        </button>
        {status?.dashboard_url && <a className={secondaryButton} href={status.dashboard_url} target="_blank" rel="noreferrer">打开 AgentTeams 控制台</a>}
      </div>
    </div>
    <div className="divide-y divide-zinc-200 px-4 sm:px-5">
      {(readError || status?.error) && <div className="py-3">
        <AgentTeamsFeedback notice={{ text: readError || status?.error || '', error: true }} />
      </div>}
      <div className="space-y-3 py-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-zinc-900">模型服务商（Higress 网关）</h3>
          <button type="button" className={secondaryButton} aria-expanded={addProvider} aria-controls="agentteams-provider-form"
            disabled={saving || !connected} onClick={() => { setAddProvider(!addProvider); setNotice(undefined) }}>
            {addProvider ? '收起接入表单' : '接入新模型服务商'}
          </button>
        </div>
        {notice && <AgentTeamsFeedback notice={notice} />}
        {providers.length > 0 && <ul className="divide-y divide-zinc-200 rounded-lg border border-zinc-200">
          {providers.map(provider => <AgentTeamsProviderRow key={provider.name} provider={provider} disabled={!connected} />)}
        </ul>}
        {!providers.length && connected && <p className="text-sm text-zinc-600">网关暂无已注册的模型服务商。</p>}
        <div id="agentteams-provider-form" hidden={!addProvider}>
          {addProvider && <form autoComplete="off" onSubmit={saveProvider} className="rounded-lg border border-zinc-200 bg-[#F8FAFC] p-3.5">
            <fieldset disabled={saving || !connected} className="grid gap-3 sm:grid-cols-2">
              <label className={agentFieldLabel}>服务商名称
                <input name="name" className={fieldClass} required pattern={providerPattern} placeholder="deepseek-research" />
              </label>
              <label className={agentFieldLabel}>厂商类型
                <select name="type" className={selectClass}>{vendorChoices.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
              </label>
              <label className={agentFieldLabel}>API Key
                <input name="api_key" type="password" autoComplete="new-password" maxLength={16384} className={fieldClass} />
              </label>
              <label className={agentFieldLabel}>Base URL（选填）
                <input name="base_url" type="url" maxLength={2048} className={fieldClass} placeholder="https://api.example.com/v1" />
              </label>
              <label className={agentFieldLabel}>验证模型 ID（选填）
                <input name="model" className={fieldClass} pattern={modelPattern} placeholder="deepseek-chat" />
                <span className="mt-1 block font-normal text-zinc-600">填写后会创建该模型的网关路由并验证连接。</span>
              </label>
              <div className="flex items-end justify-end"><button className={primaryButton}>{saving ? '接入中…' : '保存服务商'}</button></div>
            </fieldset>
          </form>}
        </div>
      </div>
      <div className="space-y-3 py-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-zinc-900">智能体独立模型配置（Manager 与专业 Worker）</h3>
          <button type="button" className={secondaryButton} disabled={!connected}
            onClick={() => { setWorkerError(''); setAddWorker(true) }}>新建金融 Worker</button>
        </div>
        {status && (status.manager || status.workers.length > 0) && <ul className="divide-y divide-zinc-200 rounded-lg border border-zinc-200">
          {status.manager && <AgentTeamsAgentRow key={'manager-' + status.manager.name} kind="manager" agent={status.manager}
            providers={providers} disabled={!connected} onApplied={refresh} />}
          {status.workers.map(agent => <AgentTeamsAgentRow key={'worker-' + agent.name} kind="worker" agent={agent}
            providers={providers} disabled={!connected} onApplied={refresh} />)}
        </ul>}
      </div>
    </div>
    {addWorker && <WorkbenchDialog title="新建金融 Worker" busy={creating} error={workerError} onClose={() => setAddWorker(false)}>
      <form onSubmit={createWorker}>
        <fieldset disabled={creating} className="grid gap-3 sm:grid-cols-2">
          <label className={agentFieldLabel}>Worker 名称<input name="name" className={fieldClass} required pattern={agentPattern} placeholder="financial-researcher" /></label>
          <label className={agentFieldLabel}>角色职责<input name="identity" className={fieldClass} required maxLength={512} placeholder="跟踪行业估值和财报" /></label>
          <label className={agentFieldLabel}>运行时
            <select name="runtime" className={selectClass} defaultValue="qwenpaw">
              {['qwenpaw', 'hermes', 'deepseek-harness', 'codex', 'claudecode', 'openhuman', 'openclaw'].map(runtime => <option key={runtime}>{runtime}</option>)}
            </select>
          </label>
          <label className={agentFieldLabel}>模型服务商<AgentTeamsProviderSelect providers={providers} /></label>
          <label className={agentFieldLabel}>模型 ID<input name="model" className={fieldClass} required pattern={modelPattern} placeholder="deepseek-chat" /></label>
          <label className={agentFieldLabel + ' sm:col-span-2'}>SOUL 指令（选填）
            <textarea name="soul" className={fieldClass} rows={4} maxLength={24000} />
          </label>
          <label className="flex items-center gap-2 text-sm text-zinc-700 sm:col-span-2">
            <input name="mcp" type="checkbox" defaultChecked className="accent-[#1D4ED8]" />绑定 MakeMoney MCP
          </label>
          <div className="flex justify-end gap-2 sm:col-span-2">
            <button type="button" className={secondaryButton} onClick={() => setAddWorker(false)}>返回</button>
            <button className={primaryButton}>{creating ? '提交中…' : '创建 Worker'}</button>
          </div>
        </fieldset>
      </form>
    </WorkbenchDialog>}
  </section>
}

function AgentTeamsProviderSelect({ providers, selected = '' }: { providers: AgentTeamsProvider[]; selected?: string }) {
  return <select className={selectClass} name="provider" defaultValue={selected}>
    {!selected && <option value="">使用默认路由</option>}
    {selected && !providers.some(provider => provider.name === selected) && <option value={selected}>{selected}</option>}
    {providers.map(provider => <option key={provider.name} value={provider.name}>{provider.name}</option>)}
  </select>
}

function AgentTeamsAgentRow({ kind, agent, providers, disabled, onApplied }: {
  kind: 'manager' | 'worker'; agent: AgentTeamsAgent; providers: AgentTeamsProvider[]; disabled: boolean; onApplied: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<AgentTeamsNotice>()
  const stopped = ['stopped', 'sleeping', 'failed'].includes(agent.phase?.toLowerCase() ?? '')
  const phase = agent.ready ? '运行中' : stopped ? '已停止' : '启动中'

  async function applyModel(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setNotice(undefined)
    try {
      await api.updateAgentTeamsAgent(kind, agent.name, {
        model: String(form.get('model')).trim(), model_provider: String(form.get('provider')) || undefined,
      })
      setNotice({ text: '模型配置已提交。' })
      await onApplied()
    } catch (error) {
      setNotice({ text: error instanceof Error ? error.message : '应用模型失败。', error: true })
    } finally {
      setBusy(false)
    }
  }

  return <li className="space-y-2 p-3">
    <div className="flex flex-wrap items-center gap-2">
      <strong className="break-all text-sm font-medium text-zinc-900">{agent.name}{kind === 'manager' ? ' · 投研经理' : ''}</strong>
      <span className={'rounded-full px-2 py-0.5 text-xs ' + (agent.ready ? 'bg-emerald-50 text-emerald-800' : 'bg-slate-100 text-slate-700')}>{phase}</span>
      {agent.runtime && <span className="font-num rounded border border-zinc-200 px-1.5 py-0.5 text-xs text-zinc-700">{agent.runtime}</span>}
    </div>
    {agent.identity && <p className="break-words text-xs text-zinc-600">{agent.identity}</p>}
    <form onSubmit={applyModel} key={JSON.stringify([agent.model_provider, agent.model])}>
      <fieldset disabled={busy || disabled} className="grid items-end gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_auto]">
        <label className={agentFieldLabel}>模型服务商<AgentTeamsProviderSelect providers={providers} selected={agent.model_provider ?? ''} /></label>
        <label className={agentFieldLabel}>模型 ID<input name="model" className={fieldClass} required pattern={modelPattern} defaultValue={agent.model ?? ''} /></label>
        <button className={secondaryButton}>{busy ? '应用中…' : '应用模型'}</button>
      </fieldset>
    </form>
    <AgentTeamsFeedback notice={notice} />
  </li>
}

function AgentTeamsProviderRow({ provider, disabled }: { provider: AgentTeamsProvider; disabled: boolean }) {
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<AgentTeamsNotice>()

  async function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const model = String(new FormData(event.currentTarget).get('model')).trim()
    setBusy(true)
    setNotice(undefined)
    try {
      const result = await api.verifyAgentTeamsProvider(provider.name, model)
      setNotice({ text: result.message, error: !result.ok })
    } catch (error) {
      setNotice({ text: error instanceof Error ? error.message : '模型验证失败。', error: true })
    } finally {
      setBusy(false)
    }
  }

  return <li className="grid items-end gap-2 p-3 sm:grid-cols-2">
    <div className="min-w-0 space-y-1">
      <h4 className="break-all text-sm font-medium text-zinc-900">{provider.name}</h4>
      <p className="text-xs text-zinc-600">{provider.type} · <span className="font-num">{provider.token_count}</span> 个密钥</p>
      {provider.base_url && <p className="break-all text-xs text-zinc-600">{provider.base_url}</p>}
    </div>
    <form onSubmit={verify}>
      <fieldset disabled={busy || disabled} className="flex items-end gap-2">
        <label className={agentFieldLabel + ' flex-1'}>验证模型 ID
          <input name="model" className={fieldClass} required pattern={modelPattern} defaultValue={Object.keys(provider.model_mapping)[0] ?? ''} />
        </label>
        <button className={secondaryButton + ' shrink-0'}>{busy ? '验证中…' : '验证模型'}</button>
      </fieldset>
    </form>
    <div className="empty:hidden sm:col-span-2"><AgentTeamsFeedback notice={notice} /></div>
  </li>
}


function SystemDiagnostics({ today, todayError, health }: {
  today?: GuardianTodayResponse
  todayError?: string
  health?: 'checking' | 'online' | 'offline'
}) {
  const heartbeat = today?.monitor_host.heartbeat
  const quoteCounts = new Map<string, number>()
  for (const holding of today?.holdings ?? []) {
    const label = quoteFreshness(holding.quote_status)
    quoteCounts.set(label, (quoteCounts.get(label) ?? 0) + 1)
  }

  return <details open className={panelClass}>
    <summary className="cursor-pointer rounded-xl p-4 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-[#1D4ED8]">系统诊断（宿主心跳与本地服务）</summary>
    {todayError && today && <p role="status" className="px-4 pb-3 text-sm text-amber-900">更新暂时失败，以下为上次读取的数据。</p>}
    <dl className="grid gap-3 px-4 pb-4 text-sm sm:grid-cols-2">
      <div><dt className="text-zinc-600">本地服务</dt><dd className="font-medium">{health === 'online' ? '已连接' : health === 'offline' ? '暂无法连接' : '正在检查'}</dd></div>
      <div><dt className="text-zinc-600">定时检查</dt><dd className="font-medium">{monitorHostLabel(today?.monitor_host.status)}</dd>
        {heartbeat && <dd className="font-num text-xs text-zinc-600">最近一次 {new Date(heartbeat).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })}</dd>}
      </div>
      <div><dt className="text-zinc-600">持仓行情</dt><dd className="font-num">{today ? Array.from(quoteCounts, ([label, count]) => `${label} ${count} 只`).join(' · ') || '暂无持仓' : todayError ? '暂无法读取' : '正在读取'}</dd></div>
      <div><dt className="text-zinc-600">风险数据</dt><dd>{today ? coverageSummary(today.coverage_gaps) || '暂无待补查项目' : todayError ? '暂无法读取' : '正在读取'}</dd></div>
    </dl>
  </details>
}

function SettingSwitch({ label, description, checked, disabled, onChange }: {
  label: string; description: string; checked: boolean; disabled: boolean; onChange: (checked: boolean) => void
}) {
  return <label className="flex cursor-pointer items-center justify-between gap-4 py-3 text-sm">
    <span><strong className="block font-medium">{label}</strong><span className="mt-1 block text-xs text-zinc-600">{description}</span></span>
    <span className="relative shrink-0">
      <input type="checkbox" role="switch" aria-label={label} checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)}
        className="peer absolute inset-0 z-10 size-full cursor-pointer opacity-0 disabled:cursor-default" />
      <span aria-hidden="true" className="block h-6 w-11 rounded-full bg-zinc-300 transition-colors peer-checked:bg-[#1D4ED8] peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-[#1D4ED8] peer-disabled:opacity-50 after:absolute after:left-0.5 after:top-0.5 after:size-5 after:rounded-full after:bg-white after:transition-transform peer-checked:after:translate-x-5" />
    </span>
  </label>
}
