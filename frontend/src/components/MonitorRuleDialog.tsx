import { useEffect, useState, type FormEvent } from 'react'
import { api, type ArmedCondition, type ExecutionMode, type GuardianAccount, type GuardianHolding, type MonitorRule, type MonitorRuleInput, type MonitorRuleType } from '../api/client'
import { actionLabels, armedKindLabels, conditionLabels } from '../monitorFormat'
import { StockSearchSelect, type SelectedStock } from './StockSearchSelect'
import { useToast } from './Toast'
import { WorkbenchDialog } from './WorkbenchDialog'
import { fieldClass, primaryButton, secondaryButton, selectClass } from './workbenchStyles'

type RuleProps = {
  arm?: false
  initialStock?: SelectedStock
  initialStopLoss?: number | string | null
  initialRule?: MonitorRule
  stopLoss?: boolean
  onClose: () => void
  onCreated: (rule: MonitorRule) => void
}

type ArmProps = {
  arm: true
  initialAccountId?: number
  initialStock?: SelectedStock
  initialQuantity?: number | null
  initialStopLoss?: number | string | null
  initialCondition?: ArmedCondition
  onClose: () => void
  onArmed: (rule: ArmedCondition) => void
}

export function MonitorRuleDialog(props: RuleProps | ArmProps) {
  return props.arm ? <ArmedProtectionForm {...props} /> : <MonitorRuleForm {...props} />
}

function MonitorRuleForm({ initialStock, initialStopLoss, initialRule, stopLoss, onClose, onCreated }: RuleProps) {
  const { showToast } = useToast()
  const [stock, setStock] = useState(initialRule ? { symbol: initialRule.symbol, name: initialRule.name } : initialStock)
  const [ruleType, setRuleType] = useState<MonitorRuleType>(initialRule?.rule_type ?? 'PRICE_BELOW')
  const [threshold, setThreshold] = useState(initialRule ? String(initialRule.threshold) : initialStopLoss != null
    ? String(initialStopLoss) : initialStock?.price && initialStock.price > 0 ? initialStock.price.toFixed(2) : '')
  const [actionSide, setActionSide] = useState<MonitorRuleInput['action_side']>(initialRule?.action_side ?? 'ALERT')
  const [quantity, setQuantity] = useState(String(initialRule?.quantity ?? 100))
  const [mode, setMode] = useState<ExecutionMode>(initialRule?.execution_mode ?? 'NOTIFY_ONLY')
  const [note, setNote] = useState(initialRule?.note ?? '')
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
      const values: Pick<MonitorRuleInput, 'threshold' | 'quantity' | 'execution_mode' | 'note'> = {
        threshold: Number(threshold),
        quantity: alertOnly ? 0 : size, execution_mode: alertOnly ? 'NOTIFY_ONLY' : mode, note: note.trim(),
      }
      const rule = initialRule ? await api.updateMonitorRule(initialRule.id, values)
        : await api.createMonitorRule({ ...values, symbol: stock.symbol, rule_type: ruleType, action_side: actionSide })
      showToast(initialRule ? '条件单已更新' : stopLoss ? '止损提醒已创建' : '条件单已创建', 'success')
      onCreated(rule)
    } catch (error) {
      setProblem(error instanceof Error ? error.message : '保存条件单失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <WorkbenchDialog title={initialRule ? '编辑条件单' : stopLoss ? '设置止损提醒' : '新建条件单'} busy={busy} error={problem} onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <fieldset disabled={busy} className="grid min-w-0 gap-4 sm:grid-cols-2">
          <div role="group" aria-label="标的" className="text-sm font-medium sm:col-span-2">
            标的
            {stock ? <div className="mt-1.5 flex min-h-10 flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-200 bg-slate-50 px-3 py-1.5">
              <span>{stock.name} <span className="font-num text-zinc-500">{stock.symbol}</span></span>
              {!stopLoss && !initialRule && <button type="button" className="cursor-pointer rounded text-xs text-[#1D4ED8] hover:underline"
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
            <select className={selectClass} value={ruleType} disabled={stopLoss || !!initialRule} onChange={(event) => {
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
            <select className={selectClass} value={actionSide} disabled={stopLoss || !!initialRule} onChange={(event) => setActionSide(event.target.value as MonitorRuleInput['action_side'])}>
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
          <button className={primaryButton} disabled={busy}>{busy ? '保存中…' : initialRule ? '保存条件单' : '创建条件单'}</button>
        </div>
      </form>
    </WorkbenchDialog>
  )
}

function ArmedProtectionForm({ initialAccountId, initialStock, initialQuantity, initialStopLoss, initialCondition, onClose, onArmed }: ArmProps) {
  const { showToast } = useToast()
  const fixedStock = initialCondition ?? initialStock
  const [accounts, setAccounts] = useState<GuardianAccount[]>([])
  const [accountId, setAccountId] = useState(initialCondition?.account_id ?? initialAccountId)
  const [positions, setPositions] = useState<{ accountId: number; holdings: GuardianHolding[] }>()
  const [symbol, setSymbol] = useState(fixedStock?.symbol ?? '')
  const [kind, setKind] = useState<ArmedCondition['rule_kind']>(initialCondition?.rule_kind ?? 'HARD_STOP_LOSS')
  const [threshold, setThreshold] = useState(String(initialCondition?.trigger_price ?? initialStopLoss ?? ''))
  const [trailing, setTrailing] = useState(initialCondition?.trailing_pct ?? '')
  const [quantity, setQuantity] = useState(String(initialCondition?.quantity_cap ?? initialQuantity ?? ''))
  const [floor, setFloor] = useState(initialCondition?.min_price_floor ?? '')
  const [expiry, setExpiry] = useState('')
  const [busy, setBusy] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [problem, setProblem] = useState('')
  const stop = kind === 'HARD_STOP_LOSS'
  const account = accounts.find((item) => item.id === accountId)
  const selectedPositions = positions?.accountId === accountId ? positions?.holdings ?? [] : []
  const holding = selectedPositions.find((item) => holdingKey(item) === symbol)
  const stock = fixedStock ?? holding
  const quantityCap = holding?.quantity ?? initialCondition?.quantity_cap ?? initialQuantity ?? undefined

  useEffect(() => {
    const controller = new AbortController()
    api.getGuardianAccounts(controller.signal).then((rows) => {
      if (controller.signal.aborted) return
      const supported = rows.filter((item) => ['MANUAL_TRACK', 'QMT_SIM', 'QMT_LIVE'].includes(item.mode))
      setAccounts(supported)
      setAccountId((current) => current ?? supported[0]?.id)
    }).catch(() => {
      if (!controller.signal.aborted) setLoadError('账户暂时无法读取，请关闭后重试。')
    })
    return () => controller.abort()
  }, [])

  useEffect(() => {
    if (!accountId || fixedStock) return
    const controller = new AbortController()
    api.getGuardianOverview(accountId, controller.signal).then(({ holdings }) => {
      if (!controller.signal.aborted) setPositions({ accountId, holdings: holdings.filter((item) => (item.quantity ?? 0) > 0) })
    }).catch(() => {
      if (!controller.signal.aborted) setLoadError('持仓暂时无法读取，请重新选择账户。')
    })
    return () => controller.abort()
  }, [accountId, fixedStock])

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!account || !stock || busy) return
    const expires = new Date(expiry)
    if (!expiry || !Number.isFinite(expires.getTime()) || expires <= new Date()) {
      setProblem('请选择晚于当前时间的有效期。')
      return
    }
    setBusy(true)
    setProblem('')
    try {
      const condition = await api.armCondition({
        account_id: account.id, symbol: stock.symbol, name: stock.name ?? '', rule_kind: kind, side: 'SELL',
        trigger_price: threshold || null, trailing_pct: stop ? null : trailing, quantity_cap: Number(quantity),
        min_price_floor: floor || null, expires_at: expires.toISOString(),
      }, initialCondition?.id)
      showToast('卖出保护已启用', 'success')
      onArmed(condition)
    } catch (error) {
      setProblem(error instanceof Error ? error.message : '启用卖出保护失败')
    } finally {
      setBusy(false)
    }
  }

  return <WorkbenchDialog title={initialCondition ? '重新授权卖出保护' : '设置确定性卖出保护'} busy={busy} error={problem || loadError} onClose={onClose}>
    <form onSubmit={submit} className="space-y-4">
      <fieldset disabled={busy} className="grid min-w-0 gap-4 sm:grid-cols-2">
        <label className="text-sm font-medium">守护账户
          <select required value={accountId ?? ''} className={selectClass} disabled={!!fixedStock} onChange={(event) => {
            setAccountId(event.target.value ? Number(event.target.value) : undefined)
            setSymbol('')
            setQuantity('')
            setThreshold('')
            setLoadError('')
          }}>
            <option value="">选择守护账户</option>
            {accounts.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
        <label className="text-sm font-medium">目标持仓
          {fixedStock ? <span className={`font-num ${fieldClass}`}>{fixedStock.name || fixedStock.symbol} · {fixedStock.symbol}</span>
            : <select required className={`font-num ${selectClass}`} value={symbol} onChange={(event) => {
              const next = selectedPositions.find((item) => holdingKey(item) === event.target.value)
              setSymbol(event.target.value)
              setQuantity(String(next?.sellable ?? next?.quantity ?? ''))
              setThreshold(String(next?.stop_loss_price ?? ''))
            }}>
              <option value="">{!accountId ? '先选择账户' : positions?.accountId !== accountId ? '正在读取持仓…' : selectedPositions.length ? '选择持仓' : '账户暂无持仓'}</option>
              {selectedPositions.map((item) => <option key={holdingKey(item)} value={holdingKey(item)}>{item.name || item.symbol} · {item.symbol}</option>)}
            </select>}
        </label>
        <label className="text-sm font-medium">保护类型
          <select className={selectClass} value={kind} onChange={(event) => {
            setKind(event.target.value as ArmedCondition['rule_kind'])
            setThreshold('')
          }}>
            {Object.entries(armedKindLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label className="text-sm font-medium">{stop ? '止损触发价（元）' : '启动价格（可选）'}
          <input required={stop} type="number" min="0.0001" step="0.0001" value={threshold} onChange={(event) => setThreshold(event.target.value)} className={`font-num ${fieldClass}`} />
        </label>
        {!stop && <label className="text-sm font-medium">较高水位回撤（%）
          <input required type="number" min="0.0001" max="99.9999" step="0.0001" value={trailing} onChange={(event) => setTrailing(event.target.value)} className={`font-num ${fieldClass}`} />
        </label>}
        <label className="text-sm font-medium">授权卖出上限（股）
          <input required type="number" min="1" max={quantityCap} step="1" value={quantity} onChange={(event) => setQuantity(event.target.value)} className={`font-num ${fieldClass}`} />
        </label>
        <label className="text-sm font-medium">最低卖出价（可选）
          <input type="number" min="0.0001" step="0.0001" value={floor} onChange={(event) => setFloor(event.target.value)} className={`font-num ${fieldClass}`} />
        </label>
        <label className="min-w-0 text-sm font-medium">授权到期（本机时间）
          <input required type="datetime-local" value={expiry} onChange={(event) => setExpiry(event.target.value)} className={`font-num max-w-full ${fieldClass}`} />
        </label>
      </fieldset>
      <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
        {account?.mode === 'QMT_LIVE' ? '实盘账户：条件满足且通过风控时，将向 miniQMT 发送卖出委托。'
          : account?.mode === 'QMT_SIM' ? '券商仿真账户：条件满足且通过风控时，将发送仿真卖出委托。'
            : account?.mode === 'MANUAL_TRACK' ? '手工跟踪账户：触发后发送卖出提醒，请在券商核对。'
              : '请选择账户查看触发后的执行方式。'}
      </p>
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className={secondaryButton} disabled={busy} onClick={onClose}>取消</button>
        <button className={primaryButton} disabled={busy || !account || !stock}>{busy ? '授权中…' : '确认启用卖出保护'}</button>
      </div>
    </form>
  </WorkbenchDialog>
}

function holdingKey(holding: GuardianHolding) {
  return `${holding.exchange}:${holding.symbol}`
}
