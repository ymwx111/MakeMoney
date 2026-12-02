import { useEffect, useState } from 'react'
import { Save, Zap, Shield, Database, Bell, RefreshCw, Radio, Server } from 'lucide-react'
import { api, type ExecutionStatus, type GuardianAccount } from '../api/client'
import { useToast } from '../components/Toast'
import { WorkbenchDialog } from '../components/WorkbenchDialog'
import { panelClass, primaryButton, secondaryButton, selectClass } from '../components/workbenchStyles'

export function SettingsPage({ onSaved, onExecutionChanged }: { onSaved: () => void; onExecutionChanged: () => void }) {
  const { showToast } = useToast()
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
  const [saving, setSaving] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [testing, setTesting] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)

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
      void fetchModels()
    }).catch((error) => {
      showToast(error instanceof Error ? error.message : '读取配置失败', 'error')
    })
  }, [])

  const handleSave = async () => {
    setSaving(true)
    setMsg(null)
    try {
      await api.updateSettings({
        llm_provider: form.llm_provider, llm_base_url: form.llm_base_url, llm_api_key: form.llm_api_key,
        llm_fast_model: form.llm_fast_model, llm_reasoning_model: form.llm_reasoning_model,
        primary_data_source: form.primary_data_source, tushare_token: form.tushare_token,
        max_single_position_pct: form.max_single_position_pct, max_total_position_pct: form.max_total_position_pct,
        max_daily_drawdown_pct: form.max_daily_drawdown_pct,
        min_cash_reserve_pct: form.min_cash_reserve_pct, block_st_stocks: form.block_st_stocks,
        webhook_type: form.webhook_type, webhook_url: form.webhook_url,
        monitor_enabled: form.monitor_enabled, briefing_enabled: form.briefing_enabled,
      })
      showToast('配置已保存并立即生效', 'success')
      onSaved()
      await fetchModels()
    } catch (e: any) {
      showToast(`保存失败：${e.message}`, 'error')
    } finally {
      setSaving(false)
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
    <div className="max-w-4xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-zinc-900">系统设置</h1>
          <p className="mt-0.5 text-sm text-zinc-500">
            配置 DeepSeek 模型路由、硬风控红线、免费 A 股数据源及盘后推送 Webhook
          </p>
        </div>
        <button
          onClick={handleSave}
          disabled={!loaded || saving || testing}
          className={primaryButton}
        >
          <Save className="h-4 w-4" />
          {saving ? '保存中…' : '保存基础设置'}
        </button>
      </div>

      <ExecutionPanel legacyEnabled={loaded ? Boolean(form.qmt_enabled) : undefined} onChanged={onExecutionChanged} />

      {/* DeepSeek LLM Config */}
      <div className="rounded-xl border border-zinc-200 bg-white p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-zinc-900">
            <Zap className="h-4 w-4 text-[#1D4ED8]" />
            DeepSeek 大模型配置（OpenAI 兼容协议）
          </div>
          <div className="flex flex-wrap items-center gap-2">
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
          </div>
        </div>
        <p className="mb-4 text-xs text-zinc-600">连通性测试使用当前模型字段，仅发起测试请求。保存基础设置后，配置才会生效。</p>
        {msg && <p role="status" className="mb-4 break-all rounded-lg border border-zinc-200 bg-slate-50 px-3 py-2 text-sm">{msg}</p>}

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
            <label htmlFor="llm-api-key" className="block text-xs font-medium text-zinc-600">DeepSeek API Key</label>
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
              <label className="block text-xs font-medium text-zinc-600">快速分析模型（分析师 / 初筛）</label>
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
                value={form.llm_fast_model || ''}
                onChange={(e) => setForm({ ...form, llm_fast_model: e.target.value })}
                className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
              />
            ) : (
              <select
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
            <label className="block text-xs font-medium text-zinc-600">深度推理模型（PM终审 / 策略诊断）</label>
            {customModelMode ? (
              <input
                value={form.llm_reasoning_model || ''}
                onChange={(e) => setForm({ ...form, llm_reasoning_model: e.target.value })}
                className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
              />
            ) : (
              <select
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

      {/* Hard Risk Controls */}
      <div className="rounded-xl border border-zinc-200 bg-white p-5">
        <div className="mb-4 flex items-center gap-2 text-sm font-semibold text-zinc-900">
          <Shield className="h-4 w-4 text-[#1D4ED8]" />
          确定性硬风控红线（代码强制执行，AI 不可绕过）
        </div>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div>
            <label htmlFor="single-position" className="block text-xs font-medium text-zinc-600">单票最大仓位上限 <span className="font-num">(0.05 ~ 0.50)</span></label>
            <input
              id="single-position"
              type="number"
              step="0.05"
              value={form.max_single_position_pct}
              onChange={(e) => setForm({ ...form, max_single_position_pct: Number(e.target.value) })}
              className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            />
          </div>
          <div>
            <label htmlFor="total-position" className="block text-xs font-medium text-zinc-600">账户总仓位上限 <span className="font-num">(0.20 ~ 1.00)</span></label>
            <input
              id="total-position"
              type="number"
              step="0.05"
              value={form.max_total_position_pct}
              onChange={(e) => setForm({ ...form, max_total_position_pct: Number(e.target.value) })}
              className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            />
          </div>
          <label className="block text-xs font-medium text-zinc-600">最低现金保留比例
            <input type="number" step="0.01" min="0" max="1" value={form.min_cash_reserve_pct}
              onChange={event => setForm({ ...form, min_cash_reserve_pct: Number(event.target.value) })}
              className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]" />
          </label>
          <label className="block text-xs font-medium text-zinc-600">单日最大回撤比例
            <input type="number" step="0.01" min="0" max="1" value={form.max_daily_drawdown_pct}
              onChange={event => setForm({ ...form, max_daily_drawdown_pct: Number(event.target.value) })}
              className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]" />
          </label>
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
          <SettingSwitch label="盘中自动盯盘" description="A 股交易时段每 15 秒巡检一次条件单和自选异动。"
            checked={Boolean(form.monitor_enabled)} disabled={!loaded || saving || testing} onChange={(monitor_enabled) => setForm({ ...form, monitor_enabled })} />
          <SettingSwitch label="自动生成早报与晚报" description="工作日北京时间 08:45 生成早报，15:40 生成晚报。"
            checked={Boolean(form.briefing_enabled)} disabled={!loaded || saving || testing} onChange={(briefing_enabled) => setForm({ ...form, briefing_enabled })} />
        </div>
      </section>

      {/* Data Sources & Webhook */}
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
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
              <label className="block text-xs font-medium text-zinc-600">推送渠道</label>
              <select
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
      </div>
    </div>
  )
}

function ExecutionPanel({ legacyEnabled, onChanged }: { legacyEnabled?: boolean; onChanged: () => void }) {
  const { showToast } = useToast()
  const [status, setStatus] = useState<ExecutionStatus>()
  const [accounts, setAccounts] = useState<GuardianAccount[]>([])
  const [cancelAccount, setCancelAccount] = useState<number>()
  const [dialog, setDialog] = useState<{ kind: 'resume'; scope: number | null } | { kind: 'cancel'; scope: number }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [feedback, setFeedback] = useState('')
  const [acknowledged, setAcknowledged] = useState(false)

  async function refresh(signal?: AbortSignal) {
    try {
      const latest = await api.getExecutionStatus(undefined, signal)
      if (!signal?.aborted) setStatus(latest)
    } catch (failure) {
      if (!signal?.aborted) setError(failure instanceof Error ? failure.message : '执行状态读取失败。')
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    void refresh(controller.signal)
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
        setFeedback(`已请求撤单 ${result.requested.length} 笔，失败 ${result.failed.length} 笔。${result.failed.map(item => ` ${item.broker_order_id} · ${item.error}`).join('')}`)
      } else if (dialog?.kind === 'resume') {
        await api.resumeExecution({ account_id: dialog.scope ?? undefined, acknowledge_unresolved: acknowledged })
        showToast('已登记显式恢复，请核对剩余熔断状态。', 'success')
      } else {
        await api.haltExecution({ reason: '用户在系统设置中触发一键熔断' })
        showToast('全局熔断已保存。', 'success')
      }
      setDialog(undefined)
      onChanged()
      await refresh()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '执行操作失败。')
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
        <p className="mt-1 text-sm text-zinc-600">旧 QMT 标记 · {legacyEnabled == null ? '读取中' : legacyEnabled ? '未授权 / 仅历史配置（原标记开启）' : '未授权 / 仅历史配置'}</p>
      </div>
      <button className={secondaryButton} disabled={busy} onClick={() => { setError(''); void refresh() }}>刷新执行状态</button>
    </div>
    <p className="text-sm">执行状态 <strong className={status?.is_halted ? 'text-amber-900' : 'text-zinc-700'}>{status ? status.is_halted ? '已熔断' : '无活动熔断' : '待核验'}</strong></p>
    {unknown > 0 && <p role="alert" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-950">有 <strong className="font-num">{unknown}</strong> 笔 UNKNOWN 委托待核对。请先在券商端核对委托与成交。</p>}
    {error && !dialog && <p role="alert" className="break-words text-sm text-amber-900">{error}</p>}
    {feedback && <p role="status" className="font-num break-all text-sm">{feedback}</p>}
    <div className="flex flex-wrap items-center gap-2">
      <button disabled={busy || halts.some(halt => halt.account_id == null)} onClick={() => void execute()}
        className={`${secondaryButton} border-red-300 text-red-700 hover:bg-red-50 hover:text-red-800`}>一键熔断</button>
      {halts.map(halt => <button key={halt.id} disabled={busy} className={secondaryButton}
        title={halt.reason} onClick={() => { setError(''); setAcknowledged(false); setDialog({ kind: 'resume', scope: halt.account_id }) }}>
        显式恢复 <span className="font-num">{accountName(halt.account_id)}</span>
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
    {dialog && <WorkbenchDialog title={dialog.kind === 'cancel' ? '确认撤挂单' : '显式恢复执行'} busy={busy} error={error} onClose={() => { setDialog(undefined); setError('') }}>
      <p className="text-sm text-zinc-700">
        {dialog.kind === 'cancel' ? <>向 <strong>{accountName(dialog.scope)}</strong> 的券商通道请求撤销可撤挂单。</>
          : <>恢复 <strong>{accountName(dialog.scope)}</strong> 作用域的执行权限，后续委托仍须通过权限与风控检查。</>}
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
