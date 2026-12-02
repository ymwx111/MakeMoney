import { useCallback, useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Activity, Bell, CircleCheck, Plus, Radar, RefreshCw, Trash2, X } from 'lucide-react'
import {
  api, fmtChinaTime, fmtPct, fmtYuan, pctClass,
  type DeployedStrategy, type ExecutionMode, type MonitorAlert, type MonitorRule,
  type MonitorRuleInput, type MonitorRuleType, type MonitorStatus,
} from '../api/client'
import { StockSearchSelect, type SelectedStock } from '../components/StockSearchSelect'
import { useToast } from '../components/Toast'

export const primaryButton = 'inline-flex min-h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg bg-[#1D4ED8] px-3.5 py-2 text-sm font-medium text-white transition-colors hover:bg-[#1E40AF] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default disabled:opacity-50'
export const secondaryButton = 'inline-flex min-h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm font-medium text-zinc-700 transition-colors hover:bg-slate-50 hover:text-[#1D4ED8] focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default disabled:opacity-50'
const fieldBase = 'mt-1.5 block w-full rounded-lg border border-zinc-200 bg-white pl-3 text-sm font-normal text-zinc-900 outline-none focus:border-[#1D4ED8] focus:ring-2 focus:ring-blue-600/20'
export const fieldClass = `${fieldBase} py-2 pr-3`
export const selectClass = `${fieldBase} h-9 min-w-0 max-w-full text-ellipsis whitespace-nowrap py-1.5 pr-7`
export const tabClass = (active: boolean) => `min-h-10 cursor-pointer rounded-t-lg border-b-2 px-3 py-2 text-left text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[#1D4ED8] ${active ? 'border-[#1D4ED8] bg-blue-50 text-[#1D4ED8]' : 'border-transparent text-zinc-600 hover:bg-slate-50'}`
const panel = 'min-w-0 rounded-xl border border-zinc-200 bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04)]'

export const executionLabels: Record<ExecutionMode, string> = {
  NOTIFY_ONLY: '仅推送提醒',
  PAPER_AUTO: '模拟全自动',
}

export const monitorStatusLabels: Record<MonitorRule['status'], string> = {
  ACTIVE: '监控中', PAUSED: '已暂停', TRIGGERED: '已触发',
}

const conditionLabels: Record<MonitorRuleType, string> = {
  PRICE_BELOW: '跌破目标价', PRICE_ABOVE: '涨破目标价',
  CHANGE_PCT_BELOW: '当日跌幅达到', CHANGE_PCT_ABOVE: '当日涨幅达到',
}

const actionLabels: Record<MonitorRuleInput['action_side'], string> = {
  BUY: '买入', SELL: '卖出', ALERT: '仅提醒',
}

const severityStyle: Record<MonitorAlert['severity'], { label: string; color: string }> = {
  SUCCESS: { label: '触价成交', color: 'bg-blue-50 text-[#1D4ED8]' },
  BLOCK: { label: '风控拦截', color: 'bg-red-50 text-red-700' },
  WARN: { label: '异动预警', color: 'bg-amber-50 text-amber-800' },
  INFO: { label: '触价提醒', color: 'bg-slate-100 text-zinc-700' },
}

export function formatMonitorRuleText(text: string): string {
  return text.replace(/\b(?:PRICE_BELOW|PRICE_ABOVE|CHANGE_PCT_BELOW|CHANGE_PCT_ABOVE)\b/g,
    (ruleType) => conditionLabels[ruleType as MonitorRuleType])
}

function formatAlertMessage(message: string): string {
  return formatMonitorRuleText(message).replace(/已模拟成交 (BUY|SELL)\b/g,
    (_, side: 'BUY' | 'SELL') => `已模拟成交${actionLabels[side]}`)
}

export function monitorCondition(rule: Pick<MonitorRuleInput, 'rule_type' | 'threshold' | 'action_side' | 'quantity'>) {
  const { rule_type, threshold, action_side, quantity } = rule
  const condition = rule_type === 'PRICE_BELOW' ? '跌破' : rule_type === 'PRICE_ABOVE' ? '涨破' : conditionLabels[rule_type]
  const target = rule_type.startsWith('PRICE_') ? fmtYuan(threshold) : fmtPct(threshold)
  return `${condition} ${target} · ${actionLabels[action_side]}${action_side === 'ALERT' ? '' : ` ${quantity} 股`}`
}

export function WorkbenchDialog({ title, busy = false, error, onClose, children }: {
  title: string
  busy?: boolean
  error?: string
  onClose: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    return () => { dialog?.close() }
  }, [])

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      aria-busy={busy}
      onCancel={(event) => {
        event.preventDefault()
        if (!busy) onClose()
      }}
      className="fixed inset-0 m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-xl overflow-y-auto rounded-xl border border-zinc-200 bg-white text-zinc-900 shadow-xl backdrop:bg-slate-900/35"
    >
      <div className="flex items-center justify-between gap-3 border-b border-zinc-200 px-5 py-3">
        <h2 id={titleId} className="text-base font-semibold tracking-tight">{title}</h2>
        <button type="button" aria-label="关闭" onClick={onClose} disabled={busy} className="inline-flex size-9 cursor-pointer items-center justify-center rounded-lg text-zinc-600 hover:bg-slate-100 disabled:opacity-50">
          <X size={18} strokeWidth={1.5} aria-hidden="true" />
        </button>
      </div>
      <div className="p-5">
        {error && <p role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        {children}
      </div>
    </dialog>
  )
}

export function MonitorRuleDialog({ initialStock, stopLoss, onClose, onCreated }: {
  initialStock?: SelectedStock
  stopLoss?: boolean
  onClose: () => void
  onCreated: (rule: MonitorRule) => void
}) {
  const { showToast } = useToast()
  const [stock, setStock] = useState(initialStock)
  const [ruleType, setRuleType] = useState<MonitorRuleType>('PRICE_BELOW')
  const [threshold, setThreshold] = useState(initialStock?.price && initialStock.price > 0 ? initialStock.price.toFixed(2) : '')
  const [actionSide, setActionSide] = useState<MonitorRuleInput['action_side']>('ALERT')
  const [quantity, setQuantity] = useState('100')
  const [mode, setMode] = useState<ExecutionMode>('NOTIFY_ONLY')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const priceRule = ruleType.startsWith('PRICE_')
  const alertOnly = actionSide === 'ALERT'

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!stock) {
      setProblem('请先选定股票')
      return
    }
    const size = Number(quantity)
    if (!alertOnly && (size < 100 || size % 100 !== 0)) {
      setProblem('买卖数量必须为 100 股的整数倍')
      return
    }
    setProblem('')
    setBusy(true)
    try {
      const rule = await api.createMonitorRule({
        symbol: stock.symbol, rule_type: ruleType, threshold: Number(threshold), action_side: actionSide,
        quantity: alertOnly ? 0 : size, execution_mode: alertOnly ? 'NOTIFY_ONLY' : mode, note: note.trim(),
      })
      showToast(stopLoss ? '止损提醒已创建' : '条件单已创建', 'success')
      onCreated(rule)
    } catch (error) {
      setProblem(error instanceof Error ? error.message : '创建条件单失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <WorkbenchDialog title={stopLoss ? '设置止损条件单' : '新建条件单'} busy={busy} error={problem} onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <fieldset disabled={busy} className="grid min-w-0 gap-4 sm:grid-cols-2">
          <div role="group" aria-label="标的" className="text-sm font-medium sm:col-span-2">
            标的
            {stock ? <div className="mt-1.5 flex min-h-10 flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-200 bg-slate-50 px-3 py-1.5">
              <span>{stock.name} <span className="font-num text-zinc-500">{stock.symbol}</span></span>
              {!stopLoss && <button type="button" className="cursor-pointer rounded text-xs text-[#1D4ED8] hover:underline"
                onClick={() => {
                  setStock(undefined)
                  if (priceRule) setThreshold('')
                }}>更换标的</button>}
            </div> : <StockSearchSelect className="mt-1.5" clearOnSelect={false} showSubmitButton onSelect={(item) => {
              setStock(item)
              setProblem('')
              if (priceRule) setThreshold(item.price && item.price > 0 ? item.price.toFixed(2) : '')
            }} />}
          </div>
          <label className="text-sm font-medium">触发条件
            <select className={selectClass} value={ruleType} disabled={stopLoss} onChange={(event) => {
              const value = event.target.value as MonitorRuleType
              if (value.startsWith('PRICE_') !== priceRule) setThreshold('')
              setRuleType(value)
            }}>
              {Object.entries(conditionLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label className="text-sm font-medium">{priceRule ? '目标价（元）' : '涨跌幅阈值（%）'}
            <input required type="number" step="any" min={priceRule ? 0.01 : ruleType === 'CHANGE_PCT_ABOVE' ? 0 : undefined}
              max={ruleType === 'CHANGE_PCT_BELOW' ? 0 : undefined}
              placeholder={priceRule ? '42.00' : ruleType === 'CHANGE_PCT_BELOW' ? '-3.00' : '3.00'}
              value={threshold} onChange={(event) => setThreshold(event.target.value)} className={`font-num ${fieldClass}`} />
          </label>
          <label className="text-sm font-medium">触发动作
            <select className={selectClass} value={actionSide} disabled={stopLoss} onChange={(event) => setActionSide(event.target.value as MonitorRuleInput['action_side'])}>
              {Object.entries(actionLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          {!alertOnly && <label className="text-sm font-medium">委托数量（100 股整数倍）
            <input required type="number" min="100" max="2147483600" step="100" value={quantity}
              onChange={(event) => setQuantity(event.target.value)} className={`font-num ${fieldClass}`} />
          </label>}
          <label className="text-sm font-medium sm:col-span-2">执行模式
            <select className={selectClass} value={alertOnly ? 'NOTIFY_ONLY' : mode} disabled={alertOnly}
              onChange={(event) => setMode(event.target.value as ExecutionMode)}>
              <option value="NOTIFY_ONLY">{alertOnly ? '仅推送提醒' : '推送提醒 + 待确认提案'}</option>
              <option value="PAPER_AUTO">模拟盘通过风控后自动执行</option>
            </select>
          </label>
          <label className="text-sm font-medium sm:col-span-2">备注（可选）
            <textarea rows={2} className={fieldClass} value={note} onChange={(event) => setNote(event.target.value)} />
          </label>
        </fieldset>
        <div className="flex justify-end gap-2">
          <button type="button" className={secondaryButton} disabled={busy} onClick={onClose}>取消</button>
          <button className={primaryButton} disabled={busy}>{busy ? '保存中…' : '创建条件单'}</button>
        </div>
      </form>
    </WorkbenchDialog>
  )
}

type MonitorTab = 'rules' | 'strategies'

export function MonitorPage({ initialTab, status, automationEnabled, onChanged }: {
  initialTab: MonitorTab
  status: MonitorStatus | null
  automationEnabled: boolean | undefined
  onChanged: () => void
}) {
  const { showToast } = useToast()
  const [tab, setTab] = useState(initialTab)
  const [rules, setRules] = useState<MonitorRule[]>([])
  const [strategies, setStrategies] = useState<DeployedStrategy[]>([])
  const [alerts, setAlerts] = useState<MonitorAlert[]>([])
  const [refreshing, setRefreshing] = useState(true)
  const [failed, setFailed] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [newRule, setNewRule] = useState(false)
  const [deletion, setDeletion] = useState<{ kind: MonitorTab; id: number; name: string } | null>(null)
  const [mutationError, setMutationError] = useState('')
  const requestId = useRef(0)
  const refresh = useCallback(async () => {
    const id = ++requestId.current
    const [ruleResult, strategyResult, alertResult] = await Promise.allSettled([
      api.listMonitorRules(), api.listDeployedStrategies(), api.listMonitorAlerts(),
    ])
    if (id !== requestId.current) return
    const unavailable: string[] = []
    if (ruleResult.status === 'fulfilled') setRules(ruleResult.value)
    else unavailable.push('条件单')
    if (strategyResult.status === 'fulfilled') setStrategies(strategyResult.value)
    else unavailable.push('已部署策略')
    if (alertResult.status === 'fulfilled') setAlerts(alertResult.value)
    else unavailable.push('预警记录')
    setFailed(unavailable)
    setRefreshing(false)
  }, [])

  useEffect(() => {
    void refresh()
    const timer = window.setInterval(() => void refresh(), (status?.interval_seconds ?? 15) * 1000)
    return () => {
      window.clearInterval(timer)
      requestId.current++
    }
  }, [refresh, status?.interval_seconds])

  const mutate = async (action: () => Promise<void>) => {
    setMutationError('')
    setBusy(true)
    try {
      await action()
      onChanged()
      await refresh()
    } catch (error) {
      const message = error instanceof Error ? error.message : '操作失败'
      if (deletion) setMutationError(message)
      else showToast(message, 'error')
    } finally {
      setBusy(false)
    }
  }

  const scan = () => mutate(async () => {
    const result = await api.scanMonitorNow()
    if (result.skipped) showToast(result.reason, 'info')
    else showToast(`巡检完成 · 检查 ${result.checked_rules} 条 · 触发 ${result.triggered_rules} 条 · 异动 ${result.anomalies} 条`, 'success')
  })

  const scanStrategies = () => mutate(async () => {
    const result = await api.scanDeployedStrategies()
    showToast(`完成 ${result.checked_strategies} 项扫描 · ${result.proposals_created} 个提案 · ${result.orders_executed} 笔模拟成交`, 'success')
  })

  const live = Boolean(status?.is_trading_time && automationEnabled !== false)
  const liveText = automationEnabled === false ? '自动巡检已关闭 · 可手动巡检'
    : !status ? '正在获取交易时段'
    : live ? `交易时段每 ${status.interval_seconds} 秒自动巡检` : '非交易时段待机 · 可手动巡检'

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <h1 className="text-xl font-semibold tracking-tight">盘中盯盘与条件单</h1>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={scan} disabled={busy} className={secondaryButton}>
            <RefreshCw size={15} strokeWidth={1.5} aria-hidden="true" /> 立即巡检一次
          </button>
          <button type="button" className={primaryButton} onClick={() => setNewRule(true)} disabled={busy}>
            <Plus size={16} strokeWidth={1.5} aria-hidden="true" /> 新建条件单
          </button>
        </div>
      </header>
      <div className={`flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-sm ${panel}`}>
        <span className={`inline-flex items-center gap-2 rounded-full px-2.5 py-1 text-xs font-medium ${live ? 'bg-blue-50 text-[#1D4ED8]' : 'bg-slate-100 text-zinc-600'}`}>
          <span className={`size-1.5 rounded-full ${live ? 'bg-[#1D4ED8] motion-safe:animate-pulse' : 'bg-zinc-400'}`} aria-hidden="true" /> {liveText}
        </span>
        {status && <span className="text-xs text-zinc-600"><span className="font-num font-semibold">{status.active_rules_count}</span> 条条件单监控中</span>}
      </div>
      {failed.length > 0 && <p role="status" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">{failed.join('、')}暂未刷新，将自动重试。</p>}
      <div className="grid items-start gap-4 lg:grid-cols-12">
        <section className={`lg:col-span-8 ${panel}`} aria-label="盯盘规则和自动策略">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200 px-3 pt-2">
            <div role="group" aria-label="盯盘类型" className="flex flex-wrap gap-1">
              <button type="button" aria-pressed={tab === 'rules'} className={tabClass(tab === 'rules')} onClick={() => setTab('rules')}>价格与涨跌条件单</button>
              <button type="button" aria-pressed={tab === 'strategies'} className={tabClass(tab === 'strategies')} onClick={() => setTab('strategies')}>已部署自动策略</button>
            </div>
            {tab === 'strategies' && <button type="button" className={`mb-1.5 ${secondaryButton}`} disabled={busy} onClick={scanStrategies}>
              <Radar size={15} strokeWidth={1.5} aria-hidden="true" /> 立即扫描策略信号
            </button>}
          </div>
          {refreshing ? <p className="px-4 py-8 text-sm text-zinc-500">正在读取盯盘数据…</p> : tab === 'rules' ? (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-100 text-zinc-600"><tr>
                  {['标的 / 代码', '触发条件', '当前价 / 距离', '执行模式', '状态', '操作'].map((label) => <th key={label} scope="col" className="whitespace-nowrap px-2.5 py-3 font-medium first:pl-4">{label}</th>)}
                </tr></thead>
                <tbody className="divide-y divide-zinc-200">
                  {rules.map((rule) => <tr key={rule.id}>
                    <td className="whitespace-nowrap py-3 pl-4 pr-2.5"><div className="font-medium">{rule.name || rule.symbol}</div><div className="font-num mt-1 text-zinc-500">{rule.symbol}</div></td>
                    <td className="px-2.5 py-3"><div className="font-num">{monitorCondition(rule)}</div>{rule.note && <div className="mt-1 max-w-40 break-words text-zinc-500">{rule.note}</div>}</td>
                    <td className="font-num whitespace-nowrap px-2.5 py-3">
                      <div>{fmtYuan(rule.current_price)} <span className={pctClass(rule.current_change_pct)}>{fmtPct(rule.current_change_pct)}</span></div>
                      <div className="mt-1 text-zinc-500">{rule.distance_pct == null ? '—' : rule.rule_type.startsWith('PRICE_') ? fmtPct(rule.distance_pct) : `${rule.distance_pct.toFixed(2)} 个百分点`}</div>
                    </td>
                    <td className="px-2.5 py-3"><ModeBadge mode={rule.execution_mode} /></td>
                    <td className="px-2.5 py-3"><StatusBadge status={rule.status} /></td>
                    <td className="px-2.5 py-3"><RowActions name={rule.name || rule.symbol} status={rule.status} busy={busy}
                      onToggle={() => void mutate(async () => { await api.setMonitorRuleStatus(rule.id, rule.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE') })}
                      onDelete={() => {
                        setMutationError('')
                        setDeletion({ kind: 'rules', id: rule.id, name: rule.name || rule.symbol })
                      }} /></td>
                  </tr>)}
                  {rules.length === 0 && <tr><td colSpan={6} className="px-4 py-8 text-center text-sm text-zinc-500">{failed.includes('条件单') ? '条件单暂不可用' : '暂无条件单，可新建价格或涨跌幅提醒'}</td></tr>}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-100 text-zinc-600"><tr>
                  {['标的', '策略与参数', '分配资金', '执行模式', '最近信号', '状态 / 操作'].map((label) => <th key={label} scope="col" className="whitespace-nowrap px-2.5 py-3 font-medium first:pl-4">{label}</th>)}
                </tr></thead>
                <tbody className="divide-y divide-zinc-200">
                  {strategies.map((strategy) => <tr key={strategy.id}>
                    <td className="whitespace-nowrap py-3 pl-4 pr-2.5"><div className="font-medium">{strategy.stock_name || strategy.symbol}</div><div className="font-num mt-1 text-zinc-500">{strategy.symbol}</div></td>
                    <td className="px-2.5 py-3">
                      <div className="font-medium">{strategy.strategy_name}</div>
                      <div className="mt-1 flex flex-wrap gap-1">
                        {Object.entries(strategy.params).map(([name, value]) => <span key={name} className="font-num rounded bg-slate-100 px-1.5 py-0.5 text-zinc-600">{name} {name.endsWith('_pct') ? fmtPct(value * 100, false) : value}</span>)}
                      </div>
                    </td>
                    <td className="font-num whitespace-nowrap px-2.5 py-3">{fmtYuan(strategy.allocated_capital)}</td>
                    <td className="px-2.5 py-3"><ModeBadge mode={strategy.execution_mode} /></td>
                    <td className="px-2.5 py-3">
                      <span className={strategy.last_signal === 'BUY' ? 'ashare-up' : strategy.last_signal === 'SELL' ? 'ashare-down' : 'text-zinc-600'}>
                        {{ BUY: '买入', SELL: '卖出', HOLD: '观望', NONE: '暂无信号' }[strategy.last_signal] ?? strategy.last_signal}
                      </span>
                      {strategy.last_signal_reason && <p className="mt-1 min-w-24 text-zinc-500">{strategy.last_signal_reason}</p>}
                      {strategy.last_checked_at && <time className="font-num mt-1 block whitespace-nowrap text-zinc-500">{fmtChinaTime(strategy.last_checked_at)}</time>}
                    </td>
                    <td className="space-y-1 px-2.5 py-3"><StatusBadge status={strategy.status} />
                      <RowActions name={strategy.strategy_name} status={strategy.status} busy={busy}
                        onToggle={() => void mutate(async () => { await api.setDeployedStrategyStatus(strategy.id, strategy.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE') })}
                        onDelete={() => {
                          setMutationError('')
                          setDeletion({ kind: 'strategies', id: strategy.id, name: strategy.strategy_name })
                        }} />
                    </td>
                  </tr>)}
                  {strategies.length === 0 && <tr><td colSpan={6} className="px-4 py-8 text-center text-sm text-zinc-500">{failed.includes('已部署策略') ? '已部署策略暂不可用' : '暂无自动策略，可在策略实验室部署回测结果'}</td></tr>}
                </tbody>
              </table>
            </div>
          )}
        </section>
        <section className={`lg:col-span-4 ${panel}`}>
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200 px-3.5 py-3">
            <h2 className="flex items-center gap-1.5 text-sm font-semibold"><Bell size={15} strokeWidth={1.5} className="text-[#1D4ED8]" aria-hidden="true" /> 盘中预警与触发记录</h2>
            <button type="button" className="inline-flex min-h-8 cursor-pointer items-center gap-1 rounded-md px-1.5 text-xs font-medium text-[#1D4ED8] hover:bg-blue-50 disabled:cursor-default disabled:opacity-50"
              disabled={busy || !(status?.unread_alerts_count || alerts.some((alert) => !alert.is_read))}
              onClick={() => void mutate(async () => {
                await api.markMonitorAlertsRead()
                setAlerts((items) => items.map((item) => ({ ...item, is_read: true })))
                showToast('预警已全部标为已读', 'success')
              })}>
              <CircleCheck size={14} strokeWidth={1.5} aria-hidden="true" /> 全部已读
            </button>
          </div>
          {alerts.length === 0 ? (
            <p className="px-4 py-8 text-sm text-zinc-500">{refreshing ? '正在读取预警…' : failed.includes('预警记录') ? '预警记录暂不可用' : '暂无盘中预警'}</p>
          ) : (
            <ol className="max-h-[38rem] overflow-y-auto px-4 py-4">
              {alerts.map((alert) => {
                const severity = severityStyle[alert.severity] ?? severityStyle.INFO
                return <li key={alert.id} className="relative ml-1.5 border-l border-zinc-200 pb-4 pl-4 last:pb-0">
                  <span className={`absolute -left-[5px] top-1.5 size-2.5 rounded-full border-2 border-white ${alert.is_read ? 'bg-zinc-300' : 'bg-[#1D4ED8]'}`} aria-hidden="true" />
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                    <span className={`rounded px-1.5 py-0.5 font-medium ${severity.color}`}>{severity.label}</span>
                    <strong>{alert.name || alert.symbol}</strong>
                    <span className="font-num text-zinc-500">{alert.symbol}</span>
                    {!alert.is_read && <span className="text-[#1D4ED8]">未读</span>}
                  </div>
                  <p className="mt-1 break-words text-xs leading-relaxed text-zinc-700">{formatAlertMessage(alert.message)}</p>
                  <div className="font-num mt-1 flex flex-wrap gap-x-2 text-xs text-zinc-500">
                    <time dateTime={alert.created_at}>{fmtChinaTime(alert.created_at)}</time>
                    {alert.trigger_price > 0 && <span>{fmtYuan(alert.trigger_price)} <span className={pctClass(alert.change_pct)}>{fmtPct(alert.change_pct)}</span></span>}
                  </div>
                </li>
              })}
            </ol>
          )}
        </section>
      </div>
      {newRule && <MonitorRuleDialog onClose={() => setNewRule(false)} onCreated={() => {
        setNewRule(false)
        setTab('rules')
        onChanged()
        void refresh()
      }} />}
      {deletion && <WorkbenchDialog title="确认删除" busy={busy} error={mutationError} onClose={() => setDeletion(null)}>
        <p className="text-sm text-zinc-700">删除「{deletion.name}」的{deletion.kind === 'rules' ? '条件单' : '自动策略'}？</p>
        <div className="mt-4 flex justify-end gap-2">
          <button type="button" className={secondaryButton} disabled={busy} onClick={() => setDeletion(null)}>取消</button>
          <button type="button" className={primaryButton} disabled={busy} onClick={() => void mutate(async () => {
            await (deletion.kind === 'rules' ? api.deleteMonitorRule(deletion.id) : api.deleteDeployedStrategy(deletion.id))
            setDeletion(null)
            showToast('已删除', 'success')
          })}>{busy ? '删除中…' : '确认删除'}</button>
        </div>
      </WorkbenchDialog>}
    </div>
  )
}

function ModeBadge({ mode }: { mode: ExecutionMode }) {
  return <span className={`inline-flex whitespace-nowrap rounded-md px-1.5 py-1 font-medium ${mode === 'PAPER_AUTO' ? 'bg-blue-50 text-[#1D4ED8]' : 'bg-slate-100 text-zinc-700'}`}>{executionLabels[mode]}</span>
}

function StatusBadge({ status }: { status: MonitorRule['status'] }) {
  return <span className={`inline-flex items-center gap-1 whitespace-nowrap ${status === 'ACTIVE' ? 'text-[#1D4ED8]' : 'text-zinc-600'}`}>
    <Activity size={12} strokeWidth={1.5} aria-hidden="true" /> {monitorStatusLabels[status]}
  </span>
}

function RowActions({ status, name, busy, onToggle, onDelete }: {
  status: MonitorRule['status']; name: string; busy: boolean; onToggle: () => void; onDelete: () => void
}) {
  return <div className="flex items-center gap-1 whitespace-nowrap">
    {status !== 'TRIGGERED' && <button type="button" aria-label={`${status === 'ACTIVE' ? '暂停' : '恢复'} ${name}`} disabled={busy} className="min-h-8 cursor-pointer rounded px-1 text-[#1D4ED8] hover:bg-blue-50 disabled:opacity-50" onClick={onToggle}>
      {status === 'ACTIVE' ? '暂停' : '恢复'}
    </button>}
    <button type="button" aria-label={`删除 ${name}`} title="删除" disabled={busy} className="inline-flex size-8 cursor-pointer items-center justify-center rounded text-zinc-600 hover:bg-red-50 hover:text-red-700 disabled:opacity-50" onClick={onDelete}><Trash2 size={14} strokeWidth={1.5} aria-hidden="true" /></button>
  </div>
}
