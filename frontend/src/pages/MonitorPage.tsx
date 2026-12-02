import { useCallback, useEffect, useRef, useState } from 'react'
import { Activity, Bell, CircleCheck, Plus, Radar, RefreshCw, ShieldAlert, Trash2 } from 'lucide-react'
import {
  api, fmtChinaTime, fmtPct, fmtYuan, pctClass,
  type ArmedCondition, type DeployedStrategy, type ExecutionMode, type ExecutionStatus, type GuardianAccount, type MonitorAlert, type MonitorRule, type MonitorStatus, type OrderIntent,
} from '../api/client'
import { MonitorRuleDialog } from '../components/MonitorRuleDialog'
import { useToast } from '../components/Toast'
import { WorkbenchDialog } from '../components/WorkbenchDialog'
import { panelClass as panel, primaryButton, secondaryButton, tabClass } from '../components/workbenchStyles'
import { armedKindLabels, armedPauseLabels, armedStatusLabels, executionIntentLabels, executionLabels, formatAlertMessage, monitorCondition, monitorStatusLabels } from '../monitorFormat'
import type { MonitorTab, RouteNavigate } from '../navigation'

const severityStyle: Record<MonitorAlert['severity'], { label: string; color: string }> = {
  SUCCESS: { label: '触价成交', color: 'bg-blue-50 text-[#1D4ED8]' },
  BLOCK: { label: '风控拦截', color: 'bg-red-50 text-red-700' },
  WARN: { label: '异动预警', color: 'bg-amber-50 text-amber-800' },
  INFO: { label: '触价提醒', color: 'bg-slate-100 text-zinc-700' },
}

export function MonitorPage({ initialTab, status, automationEnabled, accountId, monitorHost, onNavigate, onChanged }: {
  initialTab: MonitorTab
  status: MonitorStatus | null
  automationEnabled: boolean | undefined
  accountId?: number
  monitorHost?: { heartbeat: string | null; status: string }
  onNavigate?: RouteNavigate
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
  const [ruleEditor, setRuleEditor] = useState<MonitorRule | 'new'>()
  const [deletion, setDeletion] = useState<{ kind: 'rules' | 'strategies'; id: number; name: string } | null>(null)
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
        <h1 className="text-xl font-semibold tracking-tight">盘中哨兵与条件单</h1>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={scan} disabled={busy} className={secondaryButton}>
            <RefreshCw size={15} strokeWidth={1.5} aria-hidden="true" /> 立即巡检一次
          </button>
          {tab !== 'armed' && <button type="button" className={primaryButton} onClick={() => setRuleEditor('new')} disabled={busy}>
            <Plus size={16} strokeWidth={1.5} aria-hidden="true" /> 新建条件单
          </button>}
          {onNavigate && <button type="button" className={secondaryButton} onClick={() => onNavigate({ tab: 'settings', accountId })}>
            <ShieldAlert size={15} strokeWidth={1.5} aria-hidden="true" /> 实盘授权与熔断
          </button>}
        </div>
      </header>
      <div className={`flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-sm ${panel}`}>
        <span className={`inline-flex items-center gap-2 rounded-full px-2.5 py-1 text-xs font-medium ${live ? 'bg-blue-50 text-[#1D4ED8]' : 'bg-slate-100 text-zinc-600'}`}>
          <span className={`size-1.5 rounded-full ${live ? 'bg-[#1D4ED8] motion-safe:animate-pulse' : 'bg-zinc-400'}`} aria-hidden="true" /> <span className="font-num">{liveText}</span>
        </span>
        {status && <span className="text-xs text-zinc-600"><span className="font-num font-semibold">{status.active_rules_count}</span> 条条件单监控中</span>}
        <span className="text-xs text-zinc-600">宿主心跳 {monitorHost?.status === 'OK' ? '正常' : monitorHost?.status === 'STALE' ? '陈旧 · 可能存在覆盖缺口' : '未确认'}
          {monitorHost?.heartbeat && <time dateTime={monitorHost.heartbeat} className="font-num ml-2">{fmtChinaTime(monitorHost.heartbeat)}</time>}
        </span>
      </div>
      {failed.length > 0 && <p role="status" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">{failed.join('、')}暂未刷新，将自动重试。</p>}
      <div className="grid items-start gap-4 lg:grid-cols-12">
        <section className={`lg:col-span-8 ${panel}`} aria-label="盯盘规则和自动策略">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200 px-3 pt-2">
            <div role="group" aria-label="盯盘类型" className="flex flex-wrap gap-1">
              <button type="button" aria-pressed={tab === 'rules'} className={tabClass(tab === 'rules')} onClick={() => setTab('rules')}>价格与涨跌条件单</button>
              <button type="button" aria-pressed={tab === 'armed'} className={tabClass(tab === 'armed')} onClick={() => setTab('armed')}>实盘确定性条件单</button>
              <button type="button" aria-pressed={tab === 'strategies'} className={tabClass(tab === 'strategies')} onClick={() => setTab('strategies')}>已部署自动策略</button>
            </div>
            {tab === 'strategies' && <button type="button" className={`mb-1.5 ${secondaryButton}`} disabled={busy} onClick={scanStrategies}>
              <Radar size={15} strokeWidth={1.5} aria-hidden="true" /> 立即扫描策略信号
            </button>}
          </div>
          {tab === 'armed' ? <ArmedProtection key={accountId} initialAccountId={accountId} interval={status?.interval_seconds ?? 15} onChanged={onChanged} />
            : refreshing ? <p className="px-4 py-8 text-sm text-zinc-500">正在读取盯盘数据…</p> : tab === 'rules' ? (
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
                      onEdit={() => setRuleEditor(rule)}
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
                  {strategies.length === 0 && <tr><td colSpan={6} className="px-4 py-8 text-center text-sm text-zinc-500">{failed.includes('已部署策略') ? '已部署策略暂不可用' : '暂无已部署自动策略'}</td></tr>}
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
                  <p className="font-num mt-1 break-words text-xs leading-relaxed text-zinc-700">{formatAlertMessage(alert.message)}</p>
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
      {ruleEditor && <MonitorRuleDialog initialRule={ruleEditor === 'new' ? undefined : ruleEditor} onClose={() => setRuleEditor(undefined)} onCreated={() => {
        setRuleEditor(undefined)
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

function ArmedProtection({ initialAccountId, interval, onChanged }: { initialAccountId?: number; interval: number; onChanged: () => void }) {
  const { showToast } = useToast()
  const [accounts, setAccounts] = useState<GuardianAccount[]>([])
  const [accountId, setAccountId] = useState(initialAccountId)
  const [conditions, setConditions] = useState<ArmedCondition[]>()
  const [intents, setIntents] = useState<OrderIntent[]>([])
  const [execution, setExecution] = useState<ExecutionStatus>()
  const [unfinished, setUnfinished] = useState<string[]>([])
  const [editor, setEditor] = useState<ArmedCondition | 'new'>()
  const [confirm, setConfirm] = useState<{ rule: ArmedCondition; operation: 'revoke' | 'resume' }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const requestId = useRef(0)
  const scopedConditions = conditions?.filter((condition) => !accountId || condition.account_id === accountId)

  const refresh = useCallback(async () => {
    const id = ++requestId.current
    const [conditionResult, intentResult, executionResult] = await Promise.allSettled([
      api.listArmedConditions(accountId), api.listOrderIntents(accountId), api.getExecutionStatus(),
    ])
    if (id !== requestId.current) return
    const failures: string[] = []
    if (conditionResult.status === 'fulfilled') setConditions(conditionResult.value)
    else failures.push('实盘条件单')
    if (intentResult.status === 'fulfilled') setIntents(intentResult.value)
    else failures.push('委托状态')
    if (executionResult.status === 'fulfilled') setExecution(executionResult.value)
    else failures.push('熔断状态')
    setUnfinished(failures)
  }, [accountId])

  useEffect(() => {
    const controller = new AbortController()
    void api.getGuardianAccounts(controller.signal).then((rows) => {
      if (!controller.signal.aborted) setAccounts(rows.filter((row) => row.mode !== 'PAPER'))
    }).catch(() => {})
    return () => controller.abort()
  }, [])

  useEffect(() => {
    void refresh()
    const timer = window.setInterval(() => void refresh(), interval * 1000)
    return () => {
      window.clearInterval(timer)
      requestId.current++
    }
  }, [interval, refresh])

  const mutate = async (action: () => Promise<unknown>, success: string) => {
    if (busy) return
    setError('')
    setBusy(true)
    try {
      await action()
      setConfirm(undefined)
      showToast(success, 'success')
      onChanged()
      await refresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : '执行操作失败')
    } finally {
      setBusy(false)
    }
  }

  const globalHalt = execution?.halts.some((halt) => halt.account_id === null && halt.is_halted)
  const unknownIntents = intents.filter(intent => intent.status === 'UNKNOWN')

  return <div className="min-w-0">
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200 bg-slate-50 px-4 py-3">
      <div className="space-y-1">
        <p className="text-sm font-semibold">硬止损与移动止盈</p>
        <p className="text-xs text-zinc-600">手工跟踪仅提醒，券商账户按授权执行卖出。</p>
      </div>
      <div className="flex flex-wrap gap-2">
        {accounts.length > 1 && <label className="flex items-center gap-1.5 text-xs text-zinc-600">
          账户范围
          <select className="max-w-44 rounded-lg border border-zinc-200 bg-white px-2 py-1.5 text-xs" value={accountId ?? ''} onChange={(event) => {
            setConditions(undefined)
            setIntents([])
            setAccountId(event.target.value ? Number(event.target.value) : undefined)
          }}>
            <option value="">全部守护账户</option>
            {accounts.map((account) => <option key={account.id} value={account.id}>{account.name}</option>)}
          </select>
        </label>}
        <button type="button" className={primaryButton} disabled={busy} onClick={() => setEditor('new')}><Plus size={16} strokeWidth={1.5} aria-hidden="true" /> 配置卖出保护</button>
        <button type="button" disabled={busy || globalHalt} className={`${secondaryButton} border-red-200 text-red-800 hover:bg-red-50`}
          onClick={() => void mutate(() => api.haltExecution({ reason: '用户从盘中哨兵触发全局熔断' }), '全局实盘执行已熔断')}>
          <ShieldAlert size={15} strokeWidth={1.5} aria-hidden="true" /> {globalHalt ? '全局已熔断' : '一键熔断'}
        </button>
      </div>
    </div>
    {execution && (execution.is_halted || execution.unresolved_unknown_count > 0) && <p role="status" className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-900">
      {globalHalt ? '全局实盘执行已熔断。' : execution.is_halted ? '部分账户实盘执行已熔断。' : ''}
      {execution.unresolved_unknown_count > 0 && <>待核对委托 <span className="font-num font-semibold">{execution.unresolved_unknown_count}</span> 笔，请先在券商核对。</>}
    </p>}
    {unfinished.length > 0 && <p role="status" className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-900">{unfinished.join('、')}暂未刷新，将自动重试。</p>}
    {unknownIntents.length > 0 && <section aria-label="待核对委托" className="space-y-1 border-b border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-950">
      <h3 className="font-semibold">待核对委托</h3>
      <ul className="space-y-1">
        {unknownIntents.map(intent => <li key={intent.id} className="font-num break-words">
          #{intent.id} · {accounts.find(account => account.id === intent.account_id)?.name ?? `账户 ${intent.account_id}`} · {intent.symbol}
          {' · '}{intent.side === 'SELL' ? '卖出' : '买入'} {intent.quantity.toLocaleString('zh-CN')} 股
          {intent.broker_order_id && ` · 券商编号 ${intent.broker_order_id}`}
        </li>)}
      </ul>
    </section>}
    {!confirm && error && <p role="alert" className="border-b border-red-200 bg-red-50 px-4 py-2 text-sm text-red-800">{error}</p>}
    {!scopedConditions?.length ? <p className="px-4 py-8 text-sm text-zinc-600">
      {unfinished.includes('实盘条件单') ? '实盘条件单暂不可用' : scopedConditions ? '当前范围暂无确定性卖出条件单' : '正在读取实盘条件单…'}
    </p> : <ul className="divide-y divide-zinc-200">
      {scopedConditions.map((rule) => {
        const account = accounts.find((item) => item.id === rule.account_id)
        const latest = intents.find((intent) => intent.condition_id === rule.id)
        const open = rule.status === 'ARMED' || rule.status === 'PAUSED'
        const expired = Date.parse(rule.expires_at) <= Date.now()
        const canResume = rule.status === 'PAUSED' && !expired
        const canRearm = rule.status === 'REVOKED' || rule.status === 'EXPIRED' || (open && expired)
        return <li key={rule.id} className="space-y-2.5 px-4 py-3.5">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <strong>{rule.name || rule.symbol}</strong>
            <span className="font-num text-xs text-zinc-600">{rule.symbol} · #{rule.id}</span>
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs font-medium text-zinc-700">{armedKindLabels[rule.rule_kind]} · 卖出</span>
            <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${rule.status === 'PAUSED' ? 'bg-amber-50 text-amber-900' : 'bg-blue-50 text-[#1D4ED8]'}`}>{armedStatusLabels[rule.status]}</span>
          </div>
          <dl className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-3">
            <div><dt className="text-zinc-600">守护账户</dt><dd className="font-num mt-0.5">{account?.name || `#${rule.account_id}`}</dd></div>
            <div><dt className="text-zinc-600">{rule.rule_kind === 'HARD_STOP_LOSS' ? '止损触发价' : '回撤阈值'}</dt><dd className="font-num mt-0.5">{rule.rule_kind === 'HARD_STOP_LOSS' ? (rule.trigger_price ? `¥${rule.trigger_price}` : '—') : (rule.trailing_pct ? `${rule.trailing_pct}%` : '—')}</dd></div>
            <div><dt className="text-zinc-600">高水位</dt><dd className="font-num mt-0.5">{rule.high_watermark ? `¥${rule.high_watermark}` : '—'}</dd></div>
            <div><dt className="text-zinc-600">授权数量</dt><dd className="font-num mt-0.5">{rule.quantity_cap.toLocaleString('zh-CN')} 股</dd></div>
            <div><dt className="text-zinc-600">授权到期</dt><dd className="font-num mt-0.5"><time dateTime={rule.expires_at}>{fmtChinaTime(rule.expires_at)}</time></dd></div>
            <div><dt className="text-zinc-600">最近评估</dt><dd className="font-num mt-0.5">{rule.last_evaluated_at ? fmtChinaTime(rule.last_evaluated_at) : '—'}</dd></div>
          </dl>
          {rule.pause_reason && <p className="rounded bg-amber-50 px-2 py-1.5 text-xs font-medium text-amber-900">{armedPauseLabels[rule.pause_reason] ?? rule.pause_reason}</p>}
          {latest && <p className="font-num break-words text-xs text-zinc-700">
            委托 #{latest.id} · {executionIntentLabels[latest.status]}{latest.broker_order_id ? ` · 券商编号 ${latest.broker_order_id}` : ''}
            {['PART_FILLED', 'UNKNOWN'].includes(latest.status) && ' · 请在券商核对未成交余量'}
          </p>}
          {(open || canRearm) && <div className="flex flex-wrap gap-2">
            {canResume && <button type="button" className={secondaryButton} disabled={busy} onClick={() => { setError(''); setConfirm({ rule, operation: 'resume' }) }}>恢复保护</button>}
            {open && <button type="button" className={secondaryButton} disabled={busy} onClick={() => { setError(''); setConfirm({ rule, operation: 'revoke' }) }}>撤销授权</button>}
            {canRearm && <button type="button" className={secondaryButton} disabled={busy} onClick={() => setEditor(rule)}>重新授权</button>}
          </div>}
        </li>
      })}
    </ul>}
    {editor && <MonitorRuleDialog arm initialAccountId={accountId} initialCondition={editor === 'new' ? undefined : editor}
      onClose={() => setEditor(undefined)} onArmed={(condition) => {
        setEditor(undefined)
        onChanged()
        if (accountId && accountId !== condition.account_id) {
          setConditions(undefined)
          setIntents([])
          setAccountId(condition.account_id)
        } else void refresh()
      }} />}
    {confirm && <WorkbenchDialog title={confirm.operation === 'resume' ? '恢复卖出保护' : '撤销卖出授权'} busy={busy} error={error} onClose={() => { setConfirm(undefined); setError('') }}>
      <p className="font-num text-sm text-zinc-700">{confirm.rule.name || confirm.rule.symbol} · {armedKindLabels[confirm.rule.rule_kind]} #{confirm.rule.id}</p>
      <p className="mt-2 text-sm text-zinc-600">{confirm.operation === 'resume' ? '恢复后将使用新的行情评估触发条件，移动止盈重新记录高水位。' : '撤销后将停止评估此条件。已发出的委托可在系统设置单独处理。'}</p>
      <div className="mt-4 flex justify-end gap-2">
        <button type="button" className={secondaryButton} disabled={busy} onClick={() => { setConfirm(undefined); setError('') }}>取消</button>
        <button type="button" className={primaryButton} disabled={busy} onClick={() => void mutate(
          () => confirm.operation === 'resume' ? api.resumeCondition(confirm.rule.id) : api.revokeCondition(confirm.rule.id),
          confirm.operation === 'resume' ? '卖出保护已恢复' : '卖出授权已撤销',
        )}>{busy ? '处理中…' : '确认'}</button>
      </div>
    </WorkbenchDialog>}
  </div>
}

function ModeBadge({ mode }: { mode: ExecutionMode }) {
  return <span className={`inline-flex whitespace-nowrap rounded-md px-1.5 py-1 font-medium ${mode === 'PAPER_AUTO' ? 'bg-blue-50 text-[#1D4ED8]' : 'bg-slate-100 text-zinc-700'}`}>{executionLabels[mode]}</span>
}

function StatusBadge({ status }: { status: MonitorRule['status'] }) {
  return <span className={`inline-flex items-center gap-1 whitespace-nowrap ${status === 'ACTIVE' ? 'text-[#1D4ED8]' : 'text-zinc-600'}`}>
    <Activity size={12} strokeWidth={1.5} aria-hidden="true" /> {monitorStatusLabels[status]}
  </span>
}

function RowActions({ status, name, busy, onEdit, onToggle, onDelete }: {
  status: MonitorRule['status']; name: string; busy: boolean; onEdit?: () => void; onToggle: () => void; onDelete: () => void
}) {
  return <div className="flex items-center gap-1 whitespace-nowrap">
    {onEdit && status !== 'TRIGGERED' && <button type="button" aria-label={`编辑 ${name}`} disabled={busy}
      className="min-h-8 cursor-pointer rounded px-1 text-[#1D4ED8] hover:bg-blue-50 disabled:opacity-50" onClick={onEdit}>编辑</button>}
    {status !== 'TRIGGERED' && <button type="button" aria-label={`${status === 'ACTIVE' ? '暂停' : '恢复'} ${name}`} disabled={busy} className="min-h-8 cursor-pointer rounded px-1 text-[#1D4ED8] hover:bg-blue-50 disabled:opacity-50" onClick={onToggle}>
      {status === 'ACTIVE' ? '暂停' : '恢复'}
    </button>}
    <button type="button" aria-label={`删除 ${name}`} title="删除" disabled={busy} className="inline-flex size-8 cursor-pointer items-center justify-center rounded text-zinc-600 hover:bg-red-50 hover:text-red-700 disabled:opacity-50" onClick={onDelete}><Trash2 size={14} strokeWidth={1.5} aria-hidden="true" /></button>
  </div>
}
