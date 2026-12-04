import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, type ArmConditionInput, type ArmedCondition, type GuardianAccount, type GuardianHolding, type MonitorRule, type MonitorRuleType } from '../api/client'
import { actionLabels, conditionLabels } from '../monitorFormat'
import { StockSearchSelect, type SelectedStock } from './StockSearchSelect'
import { useToast } from './Toast'
import { WorkbenchDialog } from './WorkbenchDialog'
import { fieldClass, primaryButton, secondaryButton, selectClass } from './workbenchStyles'

interface Props {
  arm?: boolean
  initialAccountId?: number
  initialStock?: SelectedStock
  initialStopLoss?: number | string | null
  initialQuantity?: number | null
  initialRule?: MonitorRule
  initialCondition?: ArmedCondition
  stopLoss?: boolean
  onClose: () => void
  onCreated?: (rule: MonitorRule) => void
  onArmed?: (rule: ArmedCondition) => void
}

const symbolCode = (symbol: string) => symbol.match(/[0-9]{6}/)?.[0] ?? symbol
const isQmt = (account?: GuardianAccount) => account?.mode === 'QMT_LIVE' || account?.mode === 'QMT_SIM'

export function MonitorRuleDialog({ arm, initialAccountId, initialStock, initialStopLoss,
  initialQuantity, initialRule, initialCondition, stopLoss, onClose, onCreated, onArmed }: Props) {
  const { showToast } = useToast()
  const originalStock = initialCondition ?? initialRule ?? initialStock
  const fixedStock = Boolean(initialCondition || initialRule || stopLoss)
  const [stock, setStock] = useState<SelectedStock | undefined>(originalStock)
  const [type, setType] = useState<MonitorRuleType>(initialRule?.rule_type
    ?? (initialCondition?.rule_kind === 'TRAILING_TAKE_PROFIT' ? 'TRAILING_TAKE_PROFIT' : 'PRICE_BELOW'))
  const [threshold, setThreshold] = useState(initialRule ? String(initialRule.threshold)
    : String(initialCondition?.rule_kind === 'TRAILING_TAKE_PROFIT'
      ? initialCondition.trailing_pct ?? ''
      : initialCondition?.trigger_price ?? initialStopLoss ?? initialStock?.price?.toFixed(2) ?? ''))
  const [activationPrice, setActivationPrice] = useState(initialCondition?.rule_kind === 'TRAILING_TAKE_PROFIT'
    ? initialCondition.trigger_price ?? '' : '')
  const [step, setStep] = useState<1 | 2>(1)
  const [autoSell, setAutoSell] = useState(Boolean(initialCondition))
  const [review, setReview] = useState<ArmConditionInput>()
  const [accounts, setAccounts] = useState<GuardianAccount[]>([])
  const [accountId, setAccountId] = useState(initialCondition?.account_id ?? initialAccountId)
  const [positions, setPositions] = useState<{ accountId: number; holdings: GuardianHolding[] }>()
  const [quantity, setQuantity] = useState(initialCondition?.quantity_cap?.toString()
    ?? initialRule?.quantity.toString() ?? initialQuantity?.toString())
  const [floor, setFloor] = useState(initialCondition?.min_price_floor ?? '')
  const [expiry, setExpiry] = useState('')
  const [note, setNote] = useState(initialRule?.note ?? '')
  const [busy, setBusy] = useState(false)
  const [eligibilityError, setEligibilityError] = useState('')
  const [problem, setProblem] = useState('')
  const stepHeading = useRef<HTMLHeadingElement>(null)

  const account = accounts.find((row) => row.id === accountId)
  const holdings = positions?.accountId === accountId ? positions?.holdings ?? [] : []
  const holding = holdings.find((row) => row.symbol === symbolCode(stock?.symbol ?? ''))
  const quantityValue = quantity ?? String(holding?.sellable ?? holding?.quantity ?? '')
  const mayAuthorize = !initialRule && isQmt(account) && (holding?.quantity ?? 0) > 0
  const supportsAutoSell = type === 'PRICE_BELOW' || type === 'TRAILING_TAKE_PROFIT'
  const trailing = type === 'TRAILING_TAKE_PROFIT'
  const priceRule = type.startsWith('PRICE_')
  const existingThreshold = Boolean(initialRule && !trailing)
  const legacy = initialRule && initialRule.action_side !== 'ALERT' ? initialRule : undefined
  const needsAccount = Boolean(arm || initialAccountId || initialCondition)

  useEffect(() => {
    if (!needsAccount) return
    const controller = new AbortController()
    api.getGuardianAccounts(controller.signal).then((rows) => {
      if (controller.signal.aborted) return
      setAccounts(rows)
      setAccountId((current) => current ?? rows.find(isQmt)?.id)
    }).catch(() => {
      if (!controller.signal.aborted) setEligibilityError('账户暂时无法读取，请稍后重试。')
    })
    return () => controller.abort()
  }, [needsAccount])

  useEffect(() => {
    if (!accountId || !isQmt(account) || initialRule) return
    const controller = new AbortController()
    api.getGuardianOverview(accountId, controller.signal).then(({ holdings: rows }) => {
      if (!controller.signal.aborted) setPositions({ accountId, holdings: rows.filter((row) => (row.quantity ?? 0) > 0) })
    }).catch(() => {
      if (!controller.signal.aborted) setEligibilityError('持仓暂时无法读取，请稍后重试。')
    })
    return () => controller.abort()
  }, [accountId, account, initialRule])

  useEffect(() => {
    if (step === 2) stepHeading.current?.focus()
  }, [step, review])

  const pickStock = (item: SelectedStock, existingHolding?: GuardianHolding) => {
    setStock(item)
    setProblem('')
    setQuantity(undefined)
    if (priceRule) setThreshold(String(existingHolding?.stop_loss_price ?? item.price?.toFixed(2) ?? ''))
  }

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (busy) return
    setProblem('')
    if (!stock) {
      setProblem('请先选定股票。')
      return
    }
    if (step === 1) {
      setStep(2)
      return
    }
    const size = Number(quantityValue)
    if (autoSell && (!mayAuthorize || !supportsAutoSell || !account || !holding)) {
      setProblem('请核对该账户的持仓与卖出条件。')
      return
    }
    if (autoSell && !review && account && holding) {
      const expires = new Date(expiry)
      if (!Number.isFinite(expires.getTime()) || expires <= new Date()) {
        setProblem('请选择晚于当前时间的有效期。')
        return
      }
      if (!Number.isInteger(size) || size < 1 || size > Number(holding.quantity)) {
        setProblem('授权卖出上限须为正整数且不超过持仓股数。')
        return
      }
      if (!trailing && floor && Number(floor) > Number(threshold)) {
        setProblem('最低卖出价须低于或等于触发价。')
        return
      }
      setReview({
        account_id: account.id, symbol: holding.symbol, name: stock.name, side: 'SELL',
        rule_kind: trailing ? 'TRAILING_TAKE_PROFIT' : 'HARD_STOP_LOSS',
        trigger_price: trailing ? activationPrice || null : threshold,
        trailing_pct: trailing ? threshold : null, quantity_cap: size,
        min_price_floor: floor || null, expires_at: expires.toISOString(),
      })
      return
    }
    if (legacy && (size < 100 || size % 100 !== 0)) {
      setProblem('委托数量须为 100 股的整数倍。')
      return
    }
    setBusy(true)
    try {
      if (review) {
        const condition = await api.armCondition(review, initialCondition?.id)
        showToast('已授权自动卖出', 'success')
        if (onArmed) onArmed(condition)
        else onClose()
      } else {
        const values = {
          threshold: !initialRule && type === 'CHANGE_PCT_BELOW' ? -Number(threshold) : Number(threshold),
          quantity: legacy ? size : 0, execution_mode: legacy?.execution_mode ?? 'NOTIFY_ONLY' as const, note: note.trim(),
        }
        const rule = initialRule ? await api.updateMonitorRule(initialRule.id, values)
          : await api.createMonitorRule({ ...values, symbol: stock.symbol, rule_type: type, action_side: 'ALERT' })
        showToast(initialRule ? '盯盘规则已更新' : '盯盘提醒已创建', 'success')
        if (onCreated) onCreated(rule)
        else onClose()
      }
    } catch (error) {
      setProblem(error instanceof Error ? error.message : '选定规则暂时无法保存。')
    } finally {
      setBusy(false)
    }
  }

  return <WorkbenchDialog title={initialCondition ? '重新授权卖出保护' : initialRule ? '编辑盯盘规则' : '新建盯盘规则'}
    busy={busy} error={problem} onClose={onClose}>
    <form onSubmit={submit} className="space-y-4">
      <ol className="grid grid-cols-2 gap-2 border-b border-zinc-200 pb-3 text-sm">
        <li aria-current={step === 1 ? 'step' : undefined} className={step === 1 ? 'font-semibold text-[#1D4ED8]' : 'text-zinc-500'}>1. 设置触发条件</li>
        <li aria-current={step === 2 ? 'step' : undefined} className={step === 2 ? 'font-semibold text-[#1D4ED8]' : 'text-zinc-500'}>2. 选择触发后果</li>
      </ol>
      {step === 1 && <fieldset disabled={busy} className="grid min-w-0 gap-4 sm:grid-cols-2">
        {arm && !initialAccountId && !initialCondition && <label className="text-sm font-medium sm:col-span-2">守护账户
          <select className={selectClass} value={accountId ?? ''} onChange={(event) => {
            setAccountId(Number(event.target.value) || undefined)
            setStock(initialStock)
            setQuantity(undefined)
            setEligibilityError('')
          }}>
            <option value="">选择守护账户</option>
            {accounts.filter(isQmt).map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
          </select>
        </label>}
        <div role="group" aria-label="标的" className="min-w-0 text-sm font-medium sm:col-span-2">
          标的
          {stock ? <div className="mt-1.5 flex min-h-10 flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-200 bg-slate-50 px-3 py-1.5">
            <span className="min-w-0 break-words">{stock.name} <span className="font-num text-zinc-500">{stock.symbol}</span></span>
            {!fixedStock && <button type="button" className="cursor-pointer rounded text-xs text-[#1D4ED8] hover:underline"
              onClick={() => setStock(undefined)}>更换标的</button>}
          </div> : arm && accountId && isQmt(account) ? <select aria-label="目标持仓" required className={selectClass} value=""
            onChange={(event) => {
              const row = holdings.find((item) => String(item.id) === event.target.value)
              if (row) pickStock(row, row)
            }}>
            <option value="">{positions?.accountId !== accountId ? '正在读取持仓…' : holdings.length ? '选择持仓' : '账户暂无持仓'}</option>
            {holdings.map((row) => <option key={row.id} value={row.id}>{row.name} · {row.symbol}</option>)}
          </select> : <StockSearchSelect className="mt-1.5" clearOnSelect={false} showSubmitButton onSelect={(item) => pickStock(item)} />}
        </div>
        <label className="text-sm font-medium">触发条件
          <select className={selectClass} value={type} disabled={stopLoss || Boolean(initialRule)} onChange={(event) => {
            const next = event.target.value as MonitorRuleType
            if (!next.startsWith('PRICE_') || !priceRule) setThreshold('')
            setType(next)
            setAutoSell(Boolean(initialCondition))
          }}>
            {Object.entries(conditionLabels).filter(([value]) => !initialCondition || value === 'PRICE_BELOW' || value === 'TRAILING_TAKE_PROFIT')
              .map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label className="text-sm font-medium">{priceRule ? '目标价（元）' : trailing ? '距监控期间最高价回撤（%）' : '当日涨跌幅阈值（%）'}
          <input required type="number" min={existingThreshold ? undefined : priceRule || trailing ? 0.0001 : 0}
            max={trailing ? 99.9999 : undefined} step={!existingThreshold && (priceRule || trailing) ? '0.0001' : 'any'}
            value={threshold} onChange={(event) => setThreshold(event.target.value)} className={`font-num ${fieldClass}`} />
        </label>
        {eligibilityError && <p className="text-sm text-amber-800 sm:col-span-2">{eligibilityError}</p>}
      </fieldset>}
      {step === 2 && <fieldset disabled={busy} className="min-w-0 space-y-4">
        <h3 ref={stepHeading} tabIndex={-1} className="text-sm font-semibold focus:outline-none">{review ? '核对自动卖出授权' : '触价后做什么'}</h3>
        <p className="break-words rounded-lg bg-slate-50 px-3 py-2 text-sm text-zinc-600">
          {stock?.name} <span className="font-num">{stock?.symbol}</span> · {conditionLabels[type]} <span className="font-num">{priceRule ? `¥${threshold}` : `${threshold}%`}</span>
        </p>
        {review ? <div className="space-y-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-3 text-sm text-zinc-800">
          <p className="font-semibold text-amber-900">{account?.mode === 'QMT_LIVE'
            ? '满足条件且通过风控后，将向券商发送实盘卖出委托。'
            : '满足条件且通过风控后，将向券商发送仿真卖出委托。'}</p>
          <dl className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.7fr)] gap-x-3 gap-y-1 break-words">
            <dt className="text-zinc-600">账户</dt><dd>{account?.name}</dd>
            <dt className="text-zinc-600">授权卖出上限</dt><dd><span className="font-num">{review.quantity_cap}</span> 股</dd>
            <dt className="text-zinc-600">最低卖出价</dt><dd className="font-num">{review.min_price_floor ? `¥${review.min_price_floor}` : '未设置'}</dd>
            {trailing && <><dt className="text-zinc-600">启动价格</dt><dd className="font-num">{review.trigger_price ? `¥${review.trigger_price}` : '从下一笔有效行情开始'}</dd></>}
            <dt className="text-zinc-600">授权到期</dt><dd className="font-num">{new Date(review.expires_at).toLocaleString('zh-CN', { hour12: false })}</dd>
          </dl>
        </div> : legacy ? <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-sm font-medium">{actionLabels[legacy.action_side]}数量（股）
            <input required type="number" min="100" max="2147483600" step="100" value={quantityValue}
              onChange={(event) => setQuantity(event.target.value)} className={`font-num ${fieldClass}`} />
          </label>
          <div className="text-sm">
            <p className="font-medium">现有条件单的动作</p>
            <p className="mt-2 text-zinc-700">{legacy.execution_mode === 'PAPER_AUTO' ? '模拟执行' : '提醒并生成待确认提案'}</p>
          </div>
        </div> : <>
          <div role="radiogroup" aria-label="触发动作" className="space-y-2">
            {!initialCondition && <label className={`flex cursor-pointer items-start gap-2.5 rounded-lg border px-3 py-2.5 text-sm ${!autoSell ? 'border-[#1D4ED8] bg-blue-50' : 'border-zinc-200'}`}>
              <input type="radio" name="consequence" checked={!autoSell} onChange={() => setAutoSell(false)} className="mt-1 accent-[#1D4ED8]" />
              <span><span className="block font-semibold">仅提醒我</span><span className="block text-zinc-600">仅提醒，不下单。通过桌面工作台与已配置的飞书或企微通知。</span></span>
            </label>}
            {mayAuthorize && <label className={`flex items-start gap-2.5 rounded-lg border px-3 py-2.5 text-sm ${autoSell ? 'border-amber-300 bg-amber-50' : 'border-zinc-200'} ${supportsAutoSell ? 'cursor-pointer' : 'text-zinc-500'}`}>
              <input type="radio" name="consequence" checked={autoSell} disabled={!supportsAutoSell}
                onChange={() => setAutoSell(true)} className="mt-1 accent-[#1D4ED8]" />
              <span><span className="block font-semibold">按条件自动委托卖出（需二次确认授权）</span>
                <span className="block text-zinc-600">{!supportsAutoSell ? '自动卖出支持跌破目标价和移动回撤止盈。'
                  : account?.mode === 'QMT_LIVE' ? '满足条件且通过风控后发送实盘卖出委托。' : '满足条件且通过风控后发送券商仿真卖出委托。'}</span></span>
            </label>}
          </div>
          {initialCondition && !mayAuthorize && <p className="text-sm text-zinc-600">{eligibilityError || (account && !isQmt(account)
            ? '该账户可创建提醒，自动卖出需要券商仿真或实盘账户。'
            : positions?.accountId === accountId ? '该账户没有可用于重新授权的持仓。' : '正在核验卖出授权的券商账户与有效持仓。')}</p>}
          {autoSell && mayAuthorize && <div className="grid min-w-0 gap-3 sm:grid-cols-2">
            <label className="text-sm font-medium">授权卖出上限（股）
              <input required type="number" min="1" max={holding?.quantity ?? undefined} step="1"
                value={quantityValue}
                onChange={(event) => setQuantity(event.target.value)} className={`font-num ${fieldClass}`} />
            </label>
            <label className="text-sm font-medium">最低卖出价（元，可选）
              <input type="number" min="0.0001" max={trailing ? 999999.9999 : threshold} step="0.0001"
                value={floor} onChange={(event) => setFloor(event.target.value)} className={`font-num ${fieldClass}`} />
            </label>
            {trailing && <label className="text-sm font-medium">启动价格（元，可选）
              <input type="number" min="0.0001" max="999999.9999" step="0.0001"
                value={activationPrice} onChange={(event) => setActivationPrice(event.target.value)} className={`font-num ${fieldClass}`} />
            </label>}
            <label className="min-w-0 text-sm font-medium">授权到期（本机时间）
              <input required type="datetime-local" value={expiry} onChange={(event) => setExpiry(event.target.value)}
                className={`font-num min-w-0 max-w-full ${fieldClass}`} />
            </label>
          </div>}
        </>}
        {!autoSell && <label className="block text-sm font-medium">备注（可选）
          <textarea rows={2} className={fieldClass} value={note} onChange={(event) => setNote(event.target.value)} />
        </label>}
      </fieldset>}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className={secondaryButton} disabled={busy} onClick={() => {
          setProblem('')
          if (review) setReview(undefined)
          else if (step === 2) setStep(1)
          else onClose()
        }}>{review ? '修改授权参数' : step === 2 ? '上一步' : '取消'}</button>
        <button className={primaryButton} disabled={busy || (step === 2 && autoSell && !mayAuthorize)}>
          {busy ? '保存中…' : step === 1 ? '下一步' : review ? '确认授权自动卖出'
            : autoSell ? '核对授权范围' : initialRule ? '保存规则' : '创建提醒'}
        </button>
      </div>
    </form>
  </WorkbenchDialog>
}
