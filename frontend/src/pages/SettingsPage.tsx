import { useEffect, useState } from 'react'
import { Save, Zap, Shield, Database, Bell, RefreshCw } from 'lucide-react'
import { api } from '../api/client'

export function SettingsPage({ onSaved }: { onSaved: () => void }) {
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
    min_cash_reserve_pct: 0.15,
    block_st_stocks: true,
    webhook_type: 'feishu',
    webhook_url: '',
  })
  const [models, setModels] = useState<string[]>(['deepseek-chat', 'deepseek-reasoner'])
  const [modelSource, setModelSource] = useState<string>('default')
  const [loadingModels, setLoadingModels] = useState(false)
  const [customModelMode, setCustomModelMode] = useState(false)
  const [saving, setSaving] = useState(false)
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
    } finally {
      setLoadingModels(false)
    }
  }

  useEffect(() => {
    api.getSettings().then((data) => {
      setForm(data)
      fetchModels()
    })
  }, [])

  const handleSave = async () => {
    setSaving(true)
    setMsg(null)
    try {
      await api.updateSettings(form)
      await fetchModels()
      setMsg('配置已保存并立即生效')
      onSaved()
    } catch (e: any) {
      setMsg(`保存失败：${e.message}`)
    } finally {
      setSaving(false)
    }
  }

  const handleTestLlm = async () => {
    setTesting(true)
    setMsg(null)
    try {
      await api.updateSettings(form)
      await fetchModels()
      const res = await api.testLlm()
      setMsg(`连通性测试成功（${res.model}）：${res.reply}`)
      onSaved()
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
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-zinc-900">系统设置</h1>
          <p className="mt-0.5 text-sm text-zinc-500">
            配置 DeepSeek 模型路由、硬风控红线、免费 A 股数据源及盘后推送 Webhook
          </p>
        </div>
        <button
          onClick={handleSave}
          disabled={saving}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#1D4ED8] px-4 py-2 text-sm font-medium text-white hover:bg-[#1E40AF] disabled:opacity-60"
        >
          <Save className="h-4 w-4" />
          {saving ? '保存中...' : '保存配置'}
        </button>
      </div>

      {msg && (
        <div className="rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-3 text-sm text-blue-900">{msg}</div>
      )}

      {/* DeepSeek LLM Config */}
      <div className="rounded-xl border border-zinc-200 bg-white p-5">
        <div className="mb-4 flex items-center justify-between">
          <div className="flex items-center gap-2 text-sm font-semibold text-zinc-900">
            <Zap className="h-4 w-4 text-[#1D4ED8]" />
            DeepSeek 大模型配置（OpenAI 兼容协议）
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={fetchModels}
              disabled={loadingModels}
              className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loadingModels ? 'animate-spin' : ''}`} />
              拉取可用模型 ({modelSource === 'live' ? `${models.length}个实时` : '默认'})
            </button>
            <button
              onClick={handleTestLlm}
              disabled={testing}
              className="rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
            >
              {testing ? '测试中...' : '测试 DeepSeek 连通性'}
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div>
            <label className="block text-xs font-medium text-zinc-600">API Base URL</label>
            <input
              value={form.llm_base_url || ''}
              onChange={(e) => setForm({ ...form, llm_base_url: e.target.value })}
              className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-zinc-600">DeepSeek API Key</label>
            <input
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
            <label className="block text-xs font-medium text-zinc-600">单票最大仓位上限 (0.05 ~ 0.50)</label>
            <input
              type="number"
              step="0.05"
              value={form.max_single_position_pct}
              onChange={(e) => setForm({ ...form, max_single_position_pct: Number(e.target.value) })}
              className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-zinc-600">账户总仓位上限 (0.20 ~ 1.00)</label>
            <input
              type="number"
              step="0.05"
              value={form.max_total_position_pct}
              onChange={(e) => setForm({ ...form, max_total_position_pct: Number(e.target.value) })}
              className="font-num mt-1 w-full rounded-lg border border-zinc-200 px-3 py-2 text-sm outline-none focus:border-[#1D4ED8]"
            />
          </div>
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
