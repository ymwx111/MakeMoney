import { useState, type FormEvent } from 'react'
import { createPortal } from 'react-dom'
import { api, isCloudMode, type GuardianAccount } from '../api/client'
import { humanizeStatusText } from '../humanize'
import { WorkbenchDialog } from './WorkbenchDialog'
import { fieldClass, primaryButton, secondaryButton, selectClass } from './workbenchStyles'

export function CreateAccountDialog({ open, accountsCount, onClose, onCreated }: {
  open: boolean
  accountsCount: number
  onClose: () => void
  onCreated: (account: GuardianAccount) => void | Promise<void>
}) {
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState('')

  function close() {
    setError('')
    onClose()
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (creating) return
    const values = new FormData(event.currentTarget)
    const name = String(values.get('name') ?? '').trim()
    if (!name) {
      setError('请输入账本名称。')
      return
    }
    const mode = values.get('mode') === 'QMT_SIM' ? 'QMT_SIM' : 'MANUAL_TRACK'
    const cash = String(values.get('cash') ?? '')
    setCreating(true)
    setError('')
    try {
      const added = await api.createGuardianAccount({ name, mode, cash: cash ? Number(cash) : undefined })
      await onCreated(added)
      close()
    } catch (failure) {
      setError(humanizeStatusText(failure instanceof Error ? failure.message : '账本创建失败，请重试。'))
    } finally {
      setCreating(false)
    }
  }

  if (!open) return null

  return createPortal(
    <WorkbenchDialog title="新建持仓账本" busy={creating} error={error} onClose={close}>
      <form onSubmit={submit} className="space-y-3">
        <fieldset className="grid min-w-0 gap-3 sm:grid-cols-2" disabled={creating}>
          <label className="min-w-0 text-sm">账本名称
            <input name="name" maxLength={64} placeholder="我的实盘" defaultValue={accountsCount === 0 ? '我的实盘' : undefined} required className={fieldClass} />
          </label>
          <label className="min-w-0 text-sm">账本模式
            <span><select name="mode" defaultValue="MANUAL_TRACK" className={selectClass}>
              <option value="MANUAL_TRACK">手工跟踪</option>
              {!isCloudMode && <option value="QMT_SIM">QMT 仿真</option>}
            </select></span>
          </label>
          <label className="min-w-0 text-sm">初始现金（选填）
            <input name="cash" type="number" step="0.01" className={`font-num ${fieldClass}`} />
          </label>
        </fieldset>
        <div className="flex flex-wrap justify-end gap-2">
          <button type="button" className={secondaryButton} disabled={creating} onClick={close}>取消</button>
          <button type="submit" className={primaryButton} disabled={creating}>{creating ? '创建中…' : '创建账本'}</button>
        </div>
      </form>
    </WorkbenchDialog>,
    document.body,
  )
}
