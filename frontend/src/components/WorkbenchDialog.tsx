import { useEffect, useId, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'

export function WorkbenchDialog({ title, busy = false, error, wide = false, onClose, children }: {
  title: string
  busy?: boolean
  error?: string
  wide?: boolean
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
      onClick={(event) => {
        if (busy || event.target !== event.currentTarget) return
        const { left, right, top, bottom } = event.currentTarget.getBoundingClientRect()
        if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) onClose()
      }}
      className={`fixed inset-0 m-auto max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] overflow-y-auto rounded-xl border border-zinc-200 bg-white text-zinc-900 shadow-xl backdrop:bg-slate-900/35 ${wide ? 'max-w-4xl' : 'max-w-xl'}`}
    >
      <div className="flex items-center justify-between gap-3 border-b border-zinc-200 px-5 py-3">
        <h2 id={titleId} className="text-base font-semibold tracking-tight">{title}</h2>
        <button type="button" aria-label="关闭" onClick={onClose} disabled={busy} className="inline-flex size-9 cursor-pointer items-center justify-center rounded-lg text-zinc-600 hover:bg-slate-100 disabled:opacity-50">
          <X size={18} strokeWidth={1.5} aria-hidden="true" />
        </button>
      </div>
      <div className="p-4 sm:p-5">
        {error && <p role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        {children}
      </div>
    </dialog>
  )
}
