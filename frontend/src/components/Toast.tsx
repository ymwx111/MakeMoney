import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { CircleAlert, CircleCheck, Info } from 'lucide-react'

type ToastType = 'success' | 'error' | 'info'
type Toast = { id: number; message: string; type: ToastType }

const ToastContext = createContext<{ showToast: (message: string, type?: ToastType) => void } | null>(null)

const appearance = {
  success: { Icon: CircleCheck, color: 'bg-emerald-50 text-emerald-700' },
  error: { Icon: CircleAlert, color: 'bg-red-50 text-red-700' },
  info: { Icon: Info, color: 'bg-blue-50 text-[#1D4ED8]' },
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([])
  const nextId = useRef(0)
  const timers = useRef(new Map<number, number>())

  useEffect(() => {
    const active = timers.current
    return () => {
      active.forEach((timer) => window.clearTimeout(timer))
      active.clear()
    }
  }, [])

  const showToast = useCallback((message: string, type: ToastType = 'info') => {
    const id = nextId.current++
    setToasts((items) => [...items, { id, message, type }])
    const timer = window.setTimeout(() => {
      timers.current.delete(id)
      setToasts((items) => items.filter((item) => item.id !== id))
    }, 3000)
    timers.current.set(id, timer)
  }, [])

  const context = useMemo(() => ({ showToast }), [showToast])

  return (
    <ToastContext.Provider value={context}>
      {children}
      <div className="pointer-events-none fixed inset-x-4 top-4 z-50 ml-auto w-[calc(100%-2rem)] max-w-sm space-y-2">
        {toasts.map(({ id, message, type }) => {
          const { Icon, color } = appearance[type]
          return (
            <div key={id} role={type === 'error' ? 'alert' : 'status'} className="flex items-start gap-2.5 rounded-xl border border-zinc-200 bg-white p-3 text-sm text-zinc-800 shadow-md">
              <span className={`flex size-6 shrink-0 items-center justify-center rounded-md ${color}`}>
                <Icon size={16} strokeWidth={1.5} aria-hidden="true" />
              </span>
              <span className="min-w-0 break-words leading-6">{message}</span>
            </div>
          )
        })}
      </div>
    </ToastContext.Provider>
  )
}

export function useToast() {
  const context = useContext(ToastContext)
  if (!context) throw new Error('useToast must be used within ToastProvider')
  return context
}
