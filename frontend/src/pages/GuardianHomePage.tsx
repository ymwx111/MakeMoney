import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { AlertTriangle, FileUp, Plus, RefreshCw, ShieldAlert } from 'lucide-react'
import { api, ApiError, pctClass, type ArmedCondition, type ExecutionStatus, type GuardianAccount, type GuardianHolding, type GuardianHoldingEdit, type GuardianTodayResponse, type MarketRadar, type MonitorRule, type RiskEvidence } from '../api/client'
import { HoldingImportDialog } from '../components/HoldingImportDialog'
import { MarkdownView } from '../components/MarkdownView'
import { MonitorRuleDialog } from '../components/MonitorRuleDialog'
import { RadarSummary } from '../components/RadarSummary'
import { WorkbenchDialog } from '../components/WorkbenchDialog'
import { fieldClass, panelClass as panel, primaryButton, secondaryButton, selectClass } from '../components/workbenchStyles'
import { coverageSummary, humanizeBriefing, humanizeStatusText, protectionConsequenceLabel, quoteFreshness, riskDomainLabel, riskEvidenceStatus } from '../humanize'
import type { RouteNavigate } from '../navigation'

const accountModes = { MANUAL_TRACK: '手工跟踪', QMT_LIVE: 'QMT 实盘', QMT_SIM: 'QMT 仿真', PAPER: '模拟账本' }
const sourceLabels: Record<string, string> = { MANUAL_EDIT: '手工录入', CSV: 'CSV', EXCEL: 'Excel', TEXT: '文本导入', SCREENSHOT_OCR: '截图 OCR', QMT: 'QMT' }
const evidenceColors = { neutral: 'bg-slate-100 text-zinc-700', info: 'bg-blue-50 text-blue-900', warning: 'bg-amber-50 text-amber-950' }
const size = new Intl.NumberFormat('zh-CN')
const price = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 4 })
const format = (value: string | number | null | undefined, money = false) => value == null ? '—' : (money ? price : size).format(Number(value))
const signedMoney = (value: number | null | undefined) => `${value != null && value > 0 ? '+' : ''}${format(value, true)}`
const time = (value: string | null | undefined) => value ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '无记录'

function EvidenceBadge({ evidence, showDomain = false }: { evidence: RiskEvidence; showDomain?: boolean }) {
  const { label, tone } = riskEvidenceStatus(evidence)
  const eventCount = evidence.events.length
  return <span className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium ${eventCount ? evidenceColors.warning : evidenceColors[tone]}`}>
    {!!eventCount && <AlertTriangle size={12} aria-hidden="true" />}
    {showDomain && `${riskDomainLabel(evidence.domain)} · `}{label}{eventCount > 0 && <span className="font-num">· {eventCount} 条信息</span>}
  </span>
}

function urgency(holding: GuardianHolding) {
  const risk = holding.risk ?? []
  const stop = holding.quote_status === 'OK' && holding.stop_loss_price && holding.current_price != null && holding.current_price <= Number(holding.stop_loss_price)
  return (stop ? 100 : 0) + risk.reduce((total, item) => total + (item.events.length ? 8 : 0) + riskEvidenceStatus(item).priority, 0)
}

export function GuardianHomePage({ accounts, accountId, accountsError, today, todayError, execution, onAccountChange, onNavigate, onRefreshAccounts, onExecutionChanged, addAccountOpen, onAddAccountClose }: {
  accounts: GuardianAccount[]
  accountId?: number
  accountsError: string
  today?: GuardianTodayResponse
  todayError?: string
  execution: ExecutionStatus | null
  onAccountChange: (id: number) => void
  onNavigate: RouteNavigate
  onRefreshAccounts: () => Promise<void>
  onExecutionChanged: () => void | Promise<unknown>
  addAccountOpen?: boolean
  onAddAccountClose?: () => void
}) {
  const [radar, setRadar] = useState<MarketRadar>()
  const [radarError, setRadarError] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [notice, setNotice] = useState('')
  const [operationError, setOperationError] = useState('')
  const [busy, setBusy] = useState(false)
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState('')
  const [importOpen, setImportOpen] = useState(false)
  const [editing, setEditing] = useState<number | 'new'>()
  const [evidence, setEvidence] = useState<GuardianHolding>()
  const [deleting, setDeleting] = useState<GuardianHolding>()
  const [protection, setProtection] = useState<{ holding: GuardianHolding; arm: boolean }>()
  const [reminders, setReminders] = useState<MonitorRule[]>()
  const [armedConditions, setArmedConditions] = useState<ArmedCondition[]>()
  const account = today?.account ?? accounts.find(row => row.id === accountId)
  const holdings = [...(today?.holdings ?? [])].sort((a, b) => urgency(b) - urgency(a))
  const manual = account?.mode === 'MANUAL_TRACK'
  const loading = refreshing || (!today && !todayError)

  const refreshProtection = useCallback(async (signal?: AbortSignal) => {
    if (accountId == null) return
    const [rules, conditions] = await Promise.allSettled([api.listMonitorRules(), api.listArmedConditions(accountId, signal)])
    if (signal?.aborted) return
    setReminders(rules.status === 'fulfilled' ? rules.value : undefined)
    setArmedConditions(conditions.status === 'fulfilled' ? conditions.value : undefined)
  }, [accountId])

  useEffect(() => {
    const request = new AbortController()
    void refreshProtection(request.signal)
    return () => request.abort()
  }, [refreshProtection])

  const refreshRadar = useCallback(async (signal?: AbortSignal) => {
    setRadarError(false)
    try {
      const data = await api.getMarketRadar(signal)
      if (!signal?.aborted) setRadar(data)
    } catch {
      if (!signal?.aborted) setRadarError(true)
    }
  }, [])

  useEffect(() => {
    const request = new AbortController()
    void refreshRadar(request.signal)
    return () => request.abort()
  }, [refreshRadar])

  async function reload() {
    setRefreshing(true)
    try {
      await Promise.all([onExecutionChanged(), onRefreshAccounts(), refreshProtection()])
    } finally {
      setRefreshing(false)
    }
  }

  function closeAccountForm() {
    setCreateError('')
    onAddAccountClose?.()
  }

  async function createAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (creating) return
    const data = new FormData(event.currentTarget)
    const name = String(data.get('name') ?? '').trim()
    if (!name) {
      setCreateError('请输入账户名称。')
      return
    }
    const mode = data.get('mode') === 'QMT_SIM' ? 'QMT_SIM' : 'MANUAL_TRACK'
    const cash = String(data.get('cash') ?? '')
    setCreating(true)
    setCreateError('')
    try {
      const created = await api.createGuardianAccount({ name, mode, cash: cash ? Number(cash) : undefined })
      await onRefreshAccounts()
      closeAccountForm()
      onAccountChange(created.id)
    } catch (failure) {
      setCreateError(failure instanceof Error ? failure.message : '账户创建失败，请重试。')
    } finally {
      setCreating(false)
    }
  }

  async function mutate(task: () => Promise<unknown>, message: string) {
    if (busy) return
    setBusy(true)
    setOperationError('')
    setNotice('')
    try {
      await task()
      setEditing(undefined)
      setDeleting(undefined)
      setNotice(message)
      await reload().catch(() => {})
    } catch (failure) {
      setOperationError(failure instanceof ApiError && failure.status === 409
        ? '账户版本已更新，请刷新行情与账本，核对最新持仓后重试。'
        : failure instanceof Error ? failure.message : '操作失败，请重试。')
    } finally {
      setBusy(false)
    }
  }

  const briefing = today?.latest_briefing
  const summary = today?.summary
  const coverage = today && coverageSummary(today.coverage_gaps)
  const executionWarning = Boolean(execution?.is_halted || execution?.unresolved_unknown_count)

  function holdingProtectionLabel(row: GuardianHolding) {
    const isArmed = armedConditions?.some(rule => rule.symbol === row.symbol && rule.status === 'ARMED' && Date.parse(rule.expires_at) > Date.now())
    const reminderActive = reminders?.some(rule => rule.symbol === row.symbol && rule.status === 'ACTIVE' && rule.execution_mode === 'NOTIFY_ONLY' && rule.rule_type.startsWith('PRICE_'))
    if (isArmed && !manual) {
      if (today?.execution_alert.is_halted) return '自动卖出已暂停'
      return account?.mode === 'QMT_SIM' ? '仿真卖出已开启' : protectionConsequenceLabel('armed')
    }
    if (isArmed || reminderActive) return protectionConsequenceLabel('reminder')
    if (row.stop_loss_price == null && row.take_profit_price == null) return ''
    return reminders && armedConditions ? protectionConsequenceLabel('plan') : '提醒与授权状态待确认'
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">我的持仓</h1>
          {account && <p className="mt-1 text-sm text-zinc-600">{account.name} · {accountModes[account.mode]} · {sourceLabels[account.source] ?? '本地记录'}{account.coverage === 'PARTIAL' && ' · 部分数据待补齐'}</p>}
        </div>
      </div>

      {executionWarning && <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
        <div className="flex items-start gap-2">
          <ShieldAlert size={18} className="shrink-0" aria-hidden="true" />
          <span>{execution?.is_halted && '实盘执行已暂停。'}{Boolean(execution?.unresolved_unknown_count) && <>有 <strong className="font-num">{execution?.unresolved_unknown_count}</strong> 笔委托状态待核对。</>}</span>
        </div>
        <div className="flex flex-wrap gap-2">
          <button className={secondaryButton} onClick={() => onNavigate({ tab: 'monitor', monitorSubTab: 'armed' })}>核对待处理委托</button>
          <button className={secondaryButton} onClick={() => onNavigate({ tab: 'settings' })}>查看执行状态</button>
        </div>
      </div>}
      {(accountsError || todayError) && <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">
        <span className="break-words">读取失败 · {humanizeStatusText(todayError || accountsError)}{today && ' · 以下为上次读取的数据'}</span>
        <button className={secondaryButton} disabled={loading} onClick={() => void reload().catch(() => {})}>重试</button>
      </div>}

      <div className="grid items-start gap-4 xl:grid-cols-12">
        <div className="min-w-0 space-y-4 xl:col-span-8">
          <section className={panel} aria-label="本地账户摘要">
            <dl className="grid grid-cols-2 divide-zinc-200 sm:grid-cols-4 sm:divide-x">
              {([
                ['总持仓市值', format(summary?.total_market_value, true), ''],
                ['今日盈亏', signedMoney(summary?.today_pnl), pctClass(summary?.today_pnl)],
                ['总浮盈', signedMoney(summary?.total_pnl), pctClass(summary?.total_pnl)],
                ['本地现金', format(summary?.cash, true), ''],
              ]).map(([label, value, color]) => <div key={label} className="min-w-0 p-3">
                <dt className="text-xs text-zinc-600">{label}</dt>
                <dd className={`font-num mt-1 break-words text-sm font-semibold ${color}`}>{value}</dd>
              </div>)}
            </dl>
          </section>

          <section className={panel} aria-labelledby="holdings-heading">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200 p-3">
              <h2 id="holdings-heading" className="font-semibold">本地持仓</h2>
              <div className="flex flex-wrap gap-2">
                <button className={secondaryButton} disabled={loading || creating} onClick={() => { void reload().catch(() => {}); void refreshRadar() }}><RefreshCw size={15} aria-hidden="true" /> 刷新行情</button>
                {account && holdings.length > 0 && <button className={secondaryButton} disabled={busy} onClick={() => void mutate(() => api.runGuardianRiskScan(account.id), '检查已完成，请查看数据覆盖情况。')}>检查风险</button>}
                {manual && <button className={secondaryButton} onClick={() => setImportOpen(true)} disabled={busy}><FileUp size={15} aria-hidden="true" /> 导入持仓 / 交割单</button>}
                {manual && <button className={primaryButton} onClick={() => { setEditing('new'); setOperationError('') }} disabled={busy}><Plus size={15} aria-hidden="true" /> 新增持仓</button>}
              </div>
            </div>
            {coverage && <p className="px-3 pt-3 text-xs text-zinc-600">风险数据 · {coverage}</p>}
            {operationError && !deleting && <p role="alert" className="break-words px-3 pt-3 text-sm text-amber-900">{humanizeStatusText(operationError)}</p>}
            {notice && <p role="status" className="break-words px-3 pt-3 text-sm text-blue-900">{notice}</p>}
            {editing === 'new' && account && <HoldingEditor busy={busy} onCancel={() => setEditing(undefined)}
              onSave={(values, symbol) => void mutate(() => api.upsertGuardianHolding(account.id, { ...values, symbol, quantity: values.quantity ?? null, base_revision: account.revision }), '持仓已录入。')} />}
            {holdings.length === 0 ? <div className="space-y-2 p-4 text-sm text-zinc-600">
              <p>{loading ? '正在读取本地持仓…' : todayError || accountsError ? '暂时无法读取持仓。' : manual ? '本地账本暂无持仓，可手工录入或导入交割单。' : account ? '此账户暂无已同步持仓。' : '录入第一笔持仓后，即可在这里查看。'}</p>
              {!account && !loading && !todayError && !accountsError && <button className={secondaryButton} onClick={() => onNavigate({ tab: 'assistant' })}>前往今日与投研录入持仓</button>}
            </div> : (
              <div tabIndex={0} role="region" aria-label="持仓明细" className="max-w-full overflow-x-auto focus-visible:outline-2 focus-visible:outline-[#1D4ED8]">
                <table className="guardian-table w-full text-left text-xs">
                  <thead className="bg-slate-100 text-zinc-700">
                    <tr>{['标的', '持仓 / 可卖', '成本', '现价 / 浮盈亏', '计划止损 / 止盈', '风险检查与操作'].map(label => <th scope="col" key={label} className="px-2.5 py-2 font-medium">{label}</th>)}</tr>
                  </thead>
                  {holdings.map(row => {
                    const pnl = row.current_price != null && row.quantity != null && row.avg_cost != null ? (row.current_price - Number(row.avg_cost)) * row.quantity : null
                    const protectionLabel = holdingProtectionLabel(row)
                    return <tbody key={row.id} className="border-t border-zinc-200">
                      <tr className="align-top">
                        <td data-label="标的" className="px-2.5 py-3">
                          <button className="cursor-pointer text-left font-semibold text-[#1D4ED8] hover:underline" onClick={() => onNavigate({ tab: 'research-hub', researchSubTab: 'stock', symbol: row.symbol, accountId: account?.id })}>
                            <span className="block">{row.name || row.symbol}</span><span className="font-num font-normal text-zinc-600">{row.exchange} {row.symbol}</span>
                          </button>
                        </td>
                        <td data-label="持仓 / 可卖" className="font-num px-2.5 py-3">{format(row.quantity)} / {format(row.sellable)}</td>
                        <td data-label="成本" className="font-num px-2.5 py-3">{format(row.avg_cost, true)}</td>
                        <td data-label="现价 / 浮盈亏" className="px-2.5 py-3">
                          <div className={`font-num ${pctClass(row.current_change_pct)}`}>{format(row.current_price, true)}</div>
                          <div className={`font-num ${pctClass(pnl)}`}>{signedMoney(pnl)}</div>
                          <div className="mt-1 text-zinc-600">{quoteFreshness(row.quote_status)}</div>
                          {row.quote_as_of && <div className="font-num text-zinc-600">{time(row.quote_as_of)}</div>}
                        </td>
                        <td data-label="计划止损 / 止盈" className="px-2.5 py-3">
                          <div className="font-num">{format(row.stop_loss_price, true)} / {format(row.take_profit_price, true)}</div>
                          {protectionLabel && <div className="mt-1 text-zinc-600">{protectionLabel}</div>}
                        </td>
                        <td data-label="风险检查与操作" className="space-y-2 px-2.5 py-3">
                          <button className="flex cursor-pointer flex-wrap items-center gap-1 text-left" aria-label={`查看 ${row.symbol} 的风险检查详情`} onClick={() => setEvidence(row)}>
                            {(row.risk ?? []).map(item => <EvidenceBadge key={item.domain} evidence={item} showDomain />)}
                            <span className="text-[#1D4ED8] underline">详情</span>
                          </button>
                          <div className="flex flex-wrap gap-x-2 gap-y-2 text-[#1D4ED8]">
                            <button className="cursor-pointer hover:underline" onClick={() => setProtection({ holding: row, arm: false })}>设提醒</button>
                            {(account?.mode === 'QMT_LIVE' || account?.mode === 'QMT_SIM') && <button className="cursor-pointer hover:underline" onClick={() => setProtection({ holding: row, arm: true })}>设置自动卖出</button>}
                            {manual && <button className="cursor-pointer hover:underline" disabled={busy} onClick={() => { setEditing(row.id); setOperationError('') }}>编辑</button>}
                            {manual && <button className="cursor-pointer text-red-700 hover:underline" disabled={busy} onClick={() => { setDeleting(row); setOperationError('') }}>删除</button>}
                          </div>
                        </td>
                      </tr>
                      {editing === row.id && account && <tr className="guardian-edit"><td colSpan={6}>
                        <HoldingEditor holding={row} busy={busy} onCancel={() => setEditing(undefined)}
                          onSave={values => void mutate(() => api.patchGuardianHolding(account.id, row.id, { ...values, base_revision: account.revision }), '持仓已更新。')} />
                      </td></tr>}
                    </tbody>
                  })}
                </table>
              </div>
            )}
          </section>
        </div>

        <aside className="min-w-0 space-y-4 xl:col-span-4">
          <section className={`${panel} space-y-2 p-4`}>
            <h2 className="font-semibold">持仓早报与晚报</h2>
            {briefing ? <details className="text-sm">
              <summary className="cursor-pointer font-medium text-[#1D4ED8]">{briefing.title}</summary>
              <p className="font-num mt-1 text-xs text-zinc-600">{briefing.trade_date}</p>
              <MarkdownView text={humanizeBriefing(briefing.content)} />
            </details> : <p className="text-sm text-zinc-600">此账户暂无持仓简报。</p>}
            {today && today.pending_import_batches_count > 0 && <p className="border-t border-zinc-200 pt-2 text-sm text-zinc-600">待确认导入 <span className="font-num font-semibold">{today.pending_import_batches_count}</span> 批</p>}
          </section>

          <section className={`${panel} space-y-2 p-4`}>
            <h2 className="font-semibold">市场雷达</h2>
            {radarError && <p role="status" className="text-sm text-amber-900">行情源暂不可用{radar ? '，下方为上次数据。' : '，可使用刷新行情重试。'}</p>}
            {radar ? <RadarSummary radar={radar} /> : !radarError && <p className="text-sm text-zinc-600">正在读取市场数据…</p>}
          </section>
        </aside>
      </div>

      {addAccountOpen && <WorkbenchDialog title="添加账户" busy={creating} error={humanizeStatusText(createError)} onClose={closeAccountForm}>
        <GuardianAccountForm defaultName={accounts.length === 0 ? '我的实盘' : undefined} busy={creating} onSubmit={createAccount} onCancel={closeAccountForm} />
      </WorkbenchDialog>}
      {account && importOpen && <HoldingImportDialog accountId={account.id} revision={account.revision} holdings={holdings} onClose={() => { setImportOpen(false); void reload().catch(() => {}) }} onRefresh={reload}
        onConfirmed={() => { setImportOpen(false); setNotice('导入已确认，账本正在刷新。'); void reload().catch(() => {}) }} />}
      {deleting && account && <WorkbenchDialog title="删除本地持仓" busy={busy} error={humanizeStatusText(operationError)} onClose={() => { setDeleting(undefined); setOperationError('') }}>
        <p className="text-sm text-zinc-700">从 {account.name} 移除 {deleting.name} <span className="font-num">{deleting.symbol}</span> 的持仓记录。实际券商委托与成交独立记录。</p>
        <div className="mt-4 flex justify-end gap-2">
          <button className={secondaryButton} disabled={busy} onClick={() => { setDeleting(undefined); setOperationError('') }}>返回</button>
          <button className={`${secondaryButton} text-red-700`} disabled={busy} onClick={() => void mutate(() => api.deleteGuardianHolding(account.id, deleting.id, account.revision), '持仓已删除。')}>确认删除</button>
        </div>
      </WorkbenchDialog>}
      {evidence && <WorkbenchDialog title={`${evidence.name || evidence.symbol} · 风险检查详情`} onClose={() => setEvidence(undefined)}>
        <div className="divide-y divide-zinc-200">
          {(evidence.risk ?? []).map(item => <div key={item.domain} className="space-y-1 py-3 text-sm">
            <div className="flex flex-wrap items-center gap-2"><strong>{riskDomainLabel(item.domain)}</strong><EvidenceBadge evidence={item} /></div>
            {item.fetch_id != null && <>
              <p>{humanizeStatusText(item.verdict)}</p>
              <p className="font-num break-words text-xs text-zinc-600">数据时间 {time(item.as_of ?? item.fetched_at)} · 覆盖 {item.window_start} 至 {item.window_end}</p>
              {item.detail && <p className="break-words text-xs text-zinc-600">{humanizeStatusText(item.detail)}</p>}
            </>}
            {item.events.map(event => <div key={event.id} className="break-words">
              <span className="font-num text-xs text-zinc-600">{event.event_date}</span>{' '}
              {event.source_url && /^https?:\/\//i.test(event.source_url) ? <a className="text-[#1D4ED8] underline" href={event.source_url} target="_blank" rel="noreferrer">{event.title}</a> : event.title}
              <span className="text-xs text-zinc-600"> · {event.source}</span>
            </div>)}
          </div>)}
        </div>
      </WorkbenchDialog>}
      {protection && account && (protection.arm
        ? <MonitorRuleDialog arm initialAccountId={account.id} initialStock={protection.holding}
          initialQuantity={protection.holding.sellable} initialStopLoss={protection.holding.stop_loss_price}
          onArmed={() => { setProtection(undefined); setNotice('自动卖出规则已保存。'); void refreshProtection(); onExecutionChanged() }} onClose={() => setProtection(undefined)} />
        : <MonitorRuleDialog initialStock={protection.holding} initialStopLoss={protection.holding.stop_loss_price}
          onCreated={() => { setProtection(undefined); setNotice('条件单已保存。'); void refreshProtection(); onExecutionChanged() }} onClose={() => setProtection(undefined)} />)}
    </div>
  )
}

function GuardianAccountForm({ defaultName, busy, onSubmit, onCancel }: {
  defaultName?: string
  busy: boolean
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
  onCancel?: () => void
}) {
  return <form onSubmit={onSubmit} aria-busy={busy}>
    <fieldset disabled={busy} className="grid min-w-0 items-end gap-3 sm:grid-cols-2">
      <label className="min-w-0 text-xs font-medium text-zinc-600">账户名称
        <input name="name" required maxLength={64} defaultValue={defaultName} className={fieldClass} />
      </label>
      <label className="min-w-0 text-xs font-medium text-zinc-600">账户模式
        <select name="mode" defaultValue="MANUAL_TRACK" className={selectClass}>
          <option value="MANUAL_TRACK">手工跟踪</option>
          <option value="QMT_SIM">本地仿真</option>
        </select>
      </label>
      <label className="min-w-0 text-xs font-medium text-zinc-600">初始现金（选填）
        <input name="cash" type="number" step="0.01" className={`font-num ${fieldClass}`} />
      </label>
      <div className={`flex flex-wrap gap-2 ${onCancel ? 'justify-end' : 'sm:justify-end'}`}>
        {onCancel && <button type="button" className={secondaryButton} onClick={onCancel}>取消</button>}
        <button type="submit" className={primaryButton}>{busy ? '创建中…' : '创建账户'}</button>
      </div>
    </fieldset>
  </form>
}

function HoldingEditor({ holding, busy, onCancel, onSave }: {
  holding?: GuardianHolding
  busy: boolean
  onCancel: () => void
  onSave: (values: GuardianHoldingEdit, symbol: string) => void
}) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const value = (key: string) => String(data.get(key) ?? '').trim()
    const shares = (key: string) => value(key) === '' ? null : Number(value(key))
    const values: GuardianHoldingEdit = {
      quantity: shares('quantity'), sellable: shares('sellable'), avg_cost: value('avg_cost') || null,
      stop_loss_price: value('stop_loss_price') || null, take_profit_price: value('take_profit_price') || null,
    }
    if (holding) {
      for (const key of ['quantity', 'sellable', 'avg_cost', 'stop_loss_price', 'take_profit_price'] as const) {
        const original = holding[key]
        const edited = values[key]
        if (original == null ? edited == null : edited != null && Number(original) === Number(edited)) delete values[key]
      }
      if (Object.keys(values).length === 0) {
        onCancel()
        return
      }
    } else if (value('name')) {
      values.name = value('name')
    }
    onSave(values, value('symbol'))
  }

  return <form onSubmit={submit} className="grid grid-cols-2 items-end gap-2 border-t border-blue-100 bg-blue-50/60 p-3 sm:grid-cols-3">
    {!holding && <>
      <label className="min-w-0 text-xs font-medium">证券代码 <input name="symbol" required placeholder="600519" className={`font-num ${fieldClass}`} /></label>
      <label className="min-w-0 text-xs font-medium">证券简称 <input name="name" maxLength={64} className={fieldClass} /></label>
    </>}
    {([
      ['quantity', '持仓股数', 1], ['sellable', '可卖股数', 1], ['avg_cost', '平均成本', 0.0001],
      ['stop_loss_price', '止损价', 0.0001], ['take_profit_price', '止盈价', 0.0001],
    ] as const).map(([key, label, step]) => <label className="min-w-0 text-xs font-medium" key={key}>{label}
      <input name={key} type="number" step={step} min={key === 'avg_cost' ? undefined : 0} required={!holding && key === 'quantity'}
        defaultValue={holding?.[key] ?? ''} className={`font-num min-w-0 ${fieldClass}`} />
    </label>)}
    <div className="col-span-full flex flex-wrap justify-end gap-2">
      <button type="button" className={secondaryButton} disabled={busy} onClick={onCancel}>取消</button>
      <button type="submit" className={primaryButton} disabled={busy}>{busy ? '保存中' : '保存持仓'}</button>
    </div>
  </form>
}
