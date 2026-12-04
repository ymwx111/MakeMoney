import { useState, type FormEvent } from 'react'
import { api, ApiError, isCloudMode, type GuardianHolding, type HoldingImportPreview, type HoldingImportResolution } from '../api/client'
import { WorkbenchDialog } from './WorkbenchDialog'
import { fieldClass, primaryButton, secondaryButton, tabClass } from './workbenchStyles'

const modes = [
  { id: 'file', label: 'CSV / Excel 文件导入' },
  { id: 'text', label: '文本粘贴导入' },
  { id: 'ocr', label: '截图 OCR' },
] as const
const availableModes = isCloudMode ? [{ id: 'file', label: 'CSV 文件导入' }, modes[1]] as const : modes
const holdingFields = [
  ['quantity', '股数'], ['sellable', '可卖'], ['avg_cost', '成本'],
  ['stop_loss_price', '止损'], ['take_profit_price', '止盈'],
] as const

function canApply(action: string): action is 'ADD' | 'UPDATE' {
  return action === 'ADD' || action === 'UPDATE'
}

export function HoldingImportDialog({ accountId, revision, holdings, onClose, onConfirmed, onRefresh }: {
  accountId: number
  revision: number
  holdings: GuardianHolding[]
  onClose: () => void
  onConfirmed: () => void
  onRefresh: () => Promise<void>
}) {
  const [mode, setMode] = useState<(typeof modes)[number]['id']>('file')
  const [file, setFile] = useState<File>()
  const [image, setImage] = useState<File>()
  const [content, setContent] = useState('')
  const [preview, setPreview] = useState<HoldingImportPreview>()
  const [resolutions, setResolutions] = useState<Record<number, HoldingImportResolution>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [conflict, setConflict] = useState(false)

  async function makePreview(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    try {
      if (mode === 'text') {
        setPreview(await api.previewHoldingImport({ account_id: accountId, source_kind: 'TEXT', text: content }))
      } else {
        const upload = mode === 'ocr' ? image : file
        if (!upload) return
        const body = new FormData()
        body.set('account_id', String(accountId))
        body.set('file', upload)
        body.set('source_kind', mode === 'ocr' ? 'SCREENSHOT_OCR' : /\.xlsx?$/i.test(upload.name) ? 'EXCEL' : 'CSV')
        setPreview(await api.previewHoldingImport(body))
      }
      setResolutions({})
      setConflict(false)
    } catch (failure) {
      const detail = failure instanceof ApiError ? failure.detail : null
      setError(detail && typeof detail === 'object' && 'status' in detail && detail.status === 'UNAVAILABLE'
        ? '当前环境未安装可用的 OCR。请切换到 CSV / Excel、文本粘贴，或返回首页手工录入。'
        : failure instanceof Error ? failure.message : '生成导入预览失败。')
    } finally {
      setBusy(false)
    }
  }

  async function confirm() {
    if (!preview || busy || conflict) return
    setBusy(true)
    setError('')
    try {
      await api.confirmHoldingImport(preview.batch_id, resolutions)
      onConfirmed()
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 409) {
        setConflict(true)
        setError('账户版本已更新。刷新账户后重新生成预览，再确认本次导入。')
      } else {
        setError(failure instanceof Error ? failure.message : '确认导入失败。')
      }
    } finally {
      setBusy(false)
    }
  }

  async function refreshConflict() {
    setBusy(true)
    try {
      await onRefresh()
      setError('')
      setConflict(false)
      setPreview(undefined)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '刷新失败，请重试。')
    } finally {
      setBusy(false)
    }
  }

  const appliedCount = preview?.rows.filter(row => canApply(row.action) && resolutions[row.id] !== 'SKIP').length ?? 0

  return (
    <WorkbenchDialog title={preview ? '核对导入差异' : isCloudMode ? '导入持仓' : '导入持仓与交割单'} wide busy={busy} error={error} onClose={onClose}>
      {preview ? (
        <div className="space-y-4">
          <p className="text-sm text-zinc-600">
            {preview.kind === 'TRADE' ? '成交明细' : '持仓清单'} · {preview.coverage === 'FULL' ? '覆盖全部记录' : '覆盖部分记录'}
          </p>
          <p className="text-sm text-zinc-600">文件中未出现的持仓会保留。请逐行确认要应用的变更。</p>
          {preview.warnings.length > 0 && <ul className="space-y-1 rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
            {preview.warnings.map(warning => <li key={warning}>{warning}</li>)}
          </ul>}
          <div className="max-h-[50dvh] overflow-auto rounded-lg border border-zinc-200">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 bg-slate-100 text-zinc-700">
                <tr><th scope="col" className="p-2">行</th><th scope="col" className="p-2">导入数据</th><th scope="col" className="p-2">差异</th><th scope="col" className="p-2">处理</th></tr>
              </thead>
              <tbody className="divide-y divide-zinc-200">
                {preview.rows.map(row => {
                  const actionLabel = canApply(row.action)
                    ? conflict ? '版本冲突' : row.action === 'ADD' ? '新增' : '更新'
                    : '跳过'
                  const skipReason = canApply(row.action) ? '' : { UNCHANGED: '无变化', DUPLICATE_SKIP: '重复', KEEP_MISSING: '保留原持仓', INVALID_SKIP: '未通过校验' }[row.action]
                  const fields = row.normalized
                  const existing = row.action === 'UPDATE' && revision === preview.base_revision
                    ? holdings.find(holding => holding.exchange === fields.exchange && holding.symbol === fields.symbol) : undefined
                  return <tr key={row.id} className="align-top">
                    <td className="font-num p-2">{row.row_number}</td>
                    <td className="p-2">
                      <span className="font-num">{String(fields.symbol ?? '—')}</span> {String(fields.name ?? '')}
                      <div className="font-num mt-1 flex flex-wrap gap-x-2 break-all text-zinc-600">
                        {holdingFields.map(([key, label]) => fields[key] != null && <span key={key}>
                          {label} {existing && (existing[key] == null || Number(existing[key]) !== Number(fields[key])) ? `${existing[key] ?? '—'} → ` : ''}{fields[key]}
                        </span>)}
                        {fields.side != null && (fields.side === 'BUY' ? '买入 ' : '卖出 ')}
                        {fields.price != null && `价格 ${fields.price} `}
                        {fields.trade_date != null && `日期 ${fields.trade_date}`}
                      </div>
                      {row.warnings.map(warning => <p key={warning} className="mt-1 break-words text-zinc-600">{warning}</p>)}
                    </td>
                    <td className="p-2 font-medium">{actionLabel}{skipReason && <span className="block text-zinc-600">{skipReason}</span>}</td>
                    <td className="p-2">
                      <select aria-label={`第 ${row.row_number} 行处理方式`} className="max-w-full rounded-md border border-zinc-200 bg-white p-1"
                        value={resolutions[row.id] ?? (canApply(row.action) ? 'APPLY' : 'SKIP')}
                        disabled={busy || conflict || !canApply(row.action)}
                        onChange={event => setResolutions(previous => ({ ...previous, [row.id]: event.target.value as HoldingImportResolution }))}>
                        {canApply(row.action) && <option value="APPLY">应用</option>}
                        <option value="SKIP">跳过</option>
                      </select>
                    </td>
                  </tr>
                })}
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap justify-end gap-2">
            {conflict ? (
              <button type="button" className={primaryButton} disabled={busy} onClick={() => void refreshConflict()}>刷新账户并重新预览</button>
            ) : <>
              <button type="button" className={secondaryButton} disabled={busy} onClick={() => setPreview(undefined)}>返回来源</button>
              <button type="button" className={primaryButton} disabled={busy || preview.warnings.length > 0} onClick={() => void confirm()}>确认导入<span className="font-num">{appliedCount}</span>行</button>
            </>}
          </div>
        </div>
      ) : (
        <form className="space-y-4" onSubmit={makePreview}>
          <div className="flex flex-wrap border-b border-zinc-200" aria-label="导入来源">
            {availableModes.map(item => <button key={item.id} type="button" aria-pressed={mode === item.id} className={tabClass(mode === item.id)} disabled={busy} onClick={() => { setMode(item.id); setError('') }}>{item.label}</button>)}
          </div>
          {mode === 'text' ? (
            <label className="block text-sm font-medium">{isCloudMode ? '每行填写股票代码、股数、成本价（选填）' : '粘贴含表头的持仓或交割单'}
              <textarea required rows={6} className={`font-num ${fieldClass}`} value={content} onChange={event => setContent(event.target.value)} />
            </label>
          ) : (
            <label className="block text-sm font-medium">
              {mode === 'ocr' ? '上传券商持仓截图' : isCloudMode ? '选择持仓 CSV' : '选择持仓快照或交割单'}
              <input key={mode} type="file" className={fieldClass}
                accept={mode === 'ocr' ? 'image/png,image/jpeg,image/webp' : isCloudMode ? '.csv' : '.csv,.xlsx'}
                onChange={event => (mode === 'ocr' ? setImage : setFile)(event.target.files?.[0])} />
              {(mode === 'ocr' ? image : file) && <span className="mt-1 block break-all text-xs text-zinc-600">{(mode === 'ocr' ? image : file)?.name}</span>}
            </label>
          )}
          <div className="flex justify-end">
            <button type="submit" className={primaryButton} disabled={busy || (mode === 'text' ? !content.trim() : !(mode === 'ocr' ? image : file))}>
              {busy ? '正在生成预览' : '预览导入差异'}
            </button>
          </div>
        </form>
      )}
    </WorkbenchDialog>
  )
}
