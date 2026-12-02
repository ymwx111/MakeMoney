import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Search, X } from 'lucide-react'
import { api, fmtPct, pctClass } from '../api/client'

export interface SelectedStock {
  symbol: string
  name: string
  price?: number
  change_pct?: number
}

interface Props {
  /** Currently selected symbol (used in picker mode to show selected badge) */
  value?: string
  /** Optional display name of currently selected stock */
  selectedName?: string
  placeholder?: string
  /** Show an explicit "查询" submit button on the right */
  showSubmitButton?: boolean
  /** Clear input after selection (true for search bar, false for form field picker) */
  clearOnSelect?: boolean
  onSelect: (stock: SelectedStock) => void
  className?: string
}

export function StockSearchSelect({
  value,
  selectedName,
  placeholder = '输入 A 股代码或简称（如 600206 / 有研新材）...',
  showSubmitButton = false,
  clearOnSelect = true,
  onSelect,
  className = '',
}: Props) {
  const [text, setText] = useState(
    !clearOnSelect && value ? (selectedName ? `${selectedName} (${value})` : value) : ''
  )
  const [results, setResults] = useState<any[]>([])
  const [open, setOpen] = useState(false)
  const [searching, setSearching] = useState(false)

  const containerRef = useRef<HTMLDivElement | null>(null)
  const reqIdRef = useRef(0)
  const debounceRef = useRef<number | null>(null)

  // Keep controlled text synced in form-picker mode
  useLayoutEffect(() => {
    if (!clearOnSelect && value) {
      setText(selectedName ? `${selectedName} (${value})` : value)
    }
  }, [value, selectedName, clearOnSelect])

  // Close dropdown on click outside or Escape
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', handleClickOutside)
    document.addEventListener('keydown', handleEsc)
    return () => {
      document.removeEventListener('mousedown', handleClickOutside)
      document.removeEventListener('keydown', handleEsc)
    }
  }, [])

  const closeAndCancel = () => {
    reqIdRef.current += 1
    if (debounceRef.current) {
      window.clearTimeout(debounceRef.current)
      debounceRef.current = null
    }
    setOpen(false)
    setResults([])
    setSearching(false)
  }

  const pickItem = (item: SelectedStock) => {
    closeAndCancel()
    if (clearOnSelect) {
      setText('')
    } else {
      setText(item.name ? `${item.name} (${item.symbol})` : item.symbol)
    }
    onSelect(item)
  }

  const triggerQuery = (val: string) => {
    setText(val)
    const trimmed = val.trim()
    if (debounceRef.current) {
      window.clearTimeout(debounceRef.current)
    }
    if (!trimmed) {
      closeAndCancel()
      return
    }

    const myReqId = ++reqIdRef.current
    setSearching(true)
    debounceRef.current = window.setTimeout(async () => {
      try {
        const res = await api.searchStocks(trimmed)
        // Guard against stale async responses!
        if (myReqId !== reqIdRef.current) return
        setResults(res.items || [])
        setOpen(true)
      } catch {
        if (myReqId !== reqIdRef.current) return
        setResults([])
      } finally {
        if (myReqId === reqIdRef.current) {
          setSearching(false)
        }
      }
    }, 180)
  }

  const handleSubmit = async () => {
    const trimmed = text.trim()
    if (!trimmed) return

    // Extract 6-digit code if user typed "有研新材 (600206)" or "600206"
    const codeMatch = trimmed.match(/(\d{6})/)
    if (codeMatch) {
      const code = codeMatch[1]
      const found = results.find((r) => r.symbol === code)
      if (found) {
        pickItem({ symbol: found.symbol, name: found.name, price: found.price, change_pct: found.change_pct })
        return
      }
      // Probe live name via search API
      const myReqId = ++reqIdRef.current
      setSearching(true)
      try {
        const res = await api.searchStocks(code)
        if (myReqId !== reqIdRef.current) return
        const first = res.items?.[0]
        pickItem({
          symbol: code,
          name: first?.name || code,
          price: first?.price,
          change_pct: first?.change_pct,
        })
      } finally {
        if (myReqId === reqIdRef.current) setSearching(false)
      }
      return
    }

    if (results.length > 0) {
      const first = results[0]
      pickItem({ symbol: first.symbol, name: first.name, price: first.price, change_pct: first.change_pct })
      return
    }

    const myReqId = ++reqIdRef.current
    setSearching(true)
    try {
      const res = await api.searchStocks(trimmed)
      if (myReqId !== reqIdRef.current) return
      if (res.items && res.items.length > 0) {
        const first = res.items[0]
        pickItem({ symbol: first.symbol, name: first.name, price: first.price, change_pct: first.change_pct })
      }
    } finally {
      if (myReqId === reqIdRef.current) setSearching(false)
    }
  }

  return (
    <div ref={containerRef} className={`relative flex items-center gap-2 ${className}`}>
      <div className="relative min-w-0 flex-1">
        <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-zinc-400" />
        <input
          value={text}
          onChange={(e) => triggerQuery(e.target.value)}
          onFocus={() => {
            if (results.length > 0) setOpen(true)
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              handleSubmit()
            } else if (e.key === 'Escape') {
              setOpen(false)
            }
          }}
          placeholder={placeholder}
          className="w-full truncate rounded-lg border border-zinc-200 bg-white py-2 pl-9 pr-9 text-sm text-zinc-900 outline-none focus:border-[#1D4ED8] focus:ring-2 focus:ring-blue-600/15"
        />
        {text && (
          <button
            type="button"
            onClick={() => {
              setText('')
              closeAndCancel()
            }}
            title="清空"
            className="absolute right-2.5 top-2.5 text-zinc-400 hover:text-zinc-600"
          >
            <X className="h-4 w-4" />
          </button>
        )}

        {open && (
          <div className="absolute left-0 right-0 z-30 mt-1 max-h-64 overflow-y-auto rounded-xl border border-zinc-200 bg-white shadow-lg">
            {results.length === 0 ? (
              <div className="px-3.5 py-3 text-xs text-zinc-400">
                {searching ? '正在搜索全市场 A 股...' : '未找到匹配股票，可输入 6 位代码回车直达'}
              </div>
            ) : (
              results.map((item) => (
                <button
                  key={item.symbol}
                  type="button"
                  onMouseDown={(e) => {
                    // Use onMouseDown so click fires before input blur
                    e.preventDefault()
                    pickItem({
                      symbol: item.symbol,
                      name: item.name,
                      price: item.price,
                      change_pct: item.change_pct,
                    })
                  }}
                  className="flex w-full items-center justify-between px-3.5 py-2 text-left text-sm hover:bg-slate-50"
                >
                  <div className="min-w-0 truncate">
                    <span className="font-medium text-zinc-900">{item.name}</span>
                    <span className="font-num ml-2 text-xs text-zinc-400">{item.symbol}</span>
                  </div>
                  {item.price > 0 && (
                    <span className={`font-num ml-2 shrink-0 text-xs font-medium ${pctClass(item.change_pct)}`}>
                      ¥{Number(item.price).toFixed(2)} ({fmtPct(item.change_pct)})
                    </span>
                  )}
                </button>
              ))
            )}
          </div>
        )}
      </div>

      {showSubmitButton && (
        <button
          type="button"
          onClick={handleSubmit}
          disabled={searching}
          className="shrink-0 rounded-lg border border-zinc-200 bg-white px-3.5 py-2 text-sm font-medium text-zinc-700 hover:border-blue-300 hover:text-[#1D4ED8] disabled:opacity-60"
        >
          {searching ? '查询中' : '查询'}
        </button>
      )}
    </div>
  )
}
