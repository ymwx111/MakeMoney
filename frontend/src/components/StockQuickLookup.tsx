import { useEffect, useId, useRef, useState } from 'react'
import { ArrowRight, ChevronDown, Search, X } from 'lucide-react'
import { api, type LiveQuoteTick, type QuickStock, type QuickStockProfileData } from '../api/client'
import './StockQuickLookup.css'

export type { QuickStock } from '../api/client'

interface SearchResults {
  query: string
  items: QuickStock[]
  message: string
}

export function StockQuickLookup({ onSelect }: { onSelect: (stock: QuickStock) => void }) {
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const [results, setResults] = useState<SearchResults | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const enterPending = useRef<string | null>(null)
  const selectRef = useRef(onSelect)
  selectRef.current = onSelect
  const listId = useId()
  const query = text.trim()
  const current = results?.query === query ? results : null

  function close() {
    setOpen(false)
    enterPending.current = null
    setActive(-1)
  }

  function select(stock: QuickStock) {
    close()
    setText('')
    selectRef.current(stock)
  }

  useEffect(() => {
    if (open && active >= 0) {
      document.getElementById(listId + '-' + active)?.scrollIntoView({ block: 'nearest' })
    }
  }, [open, active, listId])

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      try {
        const { items, partial } = await api.lookupStocks(query, controller.signal)
        if (controller.signal.aborted) return
        if (enterPending.current === query && items[0]) {
          select(items[0])
        } else {
          setResults({ query, items, message: partial ? '在线目录暂时不可用，已查本地目录' : '' })
        }
      } catch {
        if (!controller.signal.aborted) {
          setResults({ query, items: [], message: '证券目录暂时无法读取，请稍后重试' })
        }
      }
      if (!controller.signal.aborted) enterPending.current = null
    }, query ? 140 : 0)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [query, open])

  function submit() {
    if (!query && active < 0) {
      setOpen(true)
      input.current?.focus()
      return
    }
    const chosen = current?.items[active >= 0 ? active : 0]
    if (chosen) select(chosen)
    else {
      enterPending.current = query
      setOpen(true)
      input.current?.focus()
    }
  }

  return <form className="sq-lookup" role="search" aria-label="股票快查"
    onSubmit={event => { event.preventDefault(); submit() }}
    onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) close() }}>
    <Search className="sq-search-icon" size={16} aria-hidden="true" />
    <input ref={input} type="text" role="combobox" aria-label="按股票代码或名称查询"
      aria-expanded={open} aria-controls={open ? listId : undefined} aria-autocomplete="list"
      aria-activedescendant={open && current?.items[active] ? listId + '-' + active : undefined}
      maxLength={64} autoComplete="off" placeholder="搜股票代码或名称" value={text}
      onFocus={() => setOpen(true)} onClick={() => setOpen(true)}
      onChange={event => { setText(event.target.value); setOpen(true); setActive(-1); enterPending.current = null }}
      onKeyDown={event => {
        if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) {
          if (event.key === 'Enter') event.preventDefault()
          return
        }
        if (event.key === 'Escape') { event.preventDefault(); close(); return }
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault()
          setOpen(true)
          const count = current?.items.length || 0
          if (count) setActive(index => event.key === 'ArrowDown' ? (index + 1) % count : (index <= 0 ? count - 1 : index - 1))
        }
      }} />
    {text && <button className="sq-clear" type="button" aria-label="清空股票搜索"
      onClick={() => { setText(''); setActive(-1); enterPending.current = null; input.current?.focus() }}><X size={14} /></button>}
    <button type="submit" className="sq-submit" aria-label="查询股票"><ArrowRight size={15} /></button>
    {open && <div className="sq-popup">
      <div className="sq-popup-label">{query ? '匹配股票' : '常查股票'}</div>
      <div role="listbox" id={listId} aria-label="股票搜索结果">
        {current?.items.map((item, idx) => <button key={item.symbol} type="button" tabIndex={-1}
          id={listId + '-' + idx} role="option" aria-selected={active === idx}
          onMouseDown={event => event.preventDefault()} onClick={() => select(item)}
          className="sq-option"><strong>{item.name}</strong><span>{item.symbol}</span></button>)}
      </div>
      <div role="status" className="sq-search-status">{!current ? '正在查找…' :
        current.message || (!current.items.length ? '没有匹配的 A 股，可换个名称或代码' : '')}</div>
    </div>}
  </form>
}

const format = (value: number | null | undefined, suffix = '', precision = 2) =>
  value == null || !Number.isFinite(value) ? '—' : value.toLocaleString('zh-CN', {
    minimumFractionDigits: precision, maximumFractionDigits: precision,
  }) + suffix

function quoteTime(value: string) {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return '时间未知'
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric',
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(date)
}

export function StockQuickProfile({ stock, liveQuote }: { stock: QuickStock; liveQuote?: LiveQuoteTick }) {
  const [data, setData] = useState<QuickStockProfileData | null>(null)
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [expanded, setExpanded] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    setData(null)
    setError('')
    setExpanded(false)
    api.getQuickStockProfile(stock.symbol, controller.signal)
      .then(profile => { if (!controller.signal.aborted) setData(profile) })
      .catch(() => { if (!controller.signal.aborted) setError(stock.symbol) })
    return () => controller.abort()
  }, [stock.symbol, refresh])

  const profile = data?.symbol === stock.symbol ? data : null
  const live = liveQuote?.symbol === stock.symbol ? liveQuote : undefined
  const quote = live ? { ...profile?.quote, ...live, previous_close: live.prev_close } : profile?.quote
  const change = quote?.change_pct
  const fields = [
    ['交易所', profile?.exchange], ['板块', profile?.board], ['行业', profile?.industry],
    ['上市日期', profile?.listing_date], ['今开', format(quote?.open, ' 元')], ['昨收', format(quote?.previous_close, ' 元')],
    ['最高', format(quote?.high, ' 元')], ['最低', format(quote?.low, ' 元')],
    ['换手率', format(quote?.turnover_rate, '%')], ['成交额', format(quote?.amount == null ? null : quote.amount / 1e8, ' 亿')],
    ['总市值', format(quote?.mv_billion, ' 亿')], ['市盈率 TTM', format(quote?.pe_ttm)], ['市净率', format(quote?.pb)],
  ]
  return <section className="sq-profile" aria-label="个股资料">
    <div className="sq-identity"><h3>{profile?.name || live?.name || stock.name || stock.symbol}</h3><span className="font-num">{stock.symbol}</span>
      <button type="button" className="sq-detail-toggle" aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}>基本资料<ChevronDown size={13} /></button></div>
    {quote ? <div className="sq-price-line font-num">
      <strong>{format(quote.price)}<small> 元</small></strong>
      {change != null && <span className={change > 0 ? 'up' : change < 0 ? 'down' : ''}>{change > 0 ? '+' : ''}{format(change, '%')}</span>}
      <small>{live?.source ?? profile?.quote_source}{!live && profile?.quote_cached && '缓存'} · <time dateTime={quote.as_of}>{quoteTime(quote.as_of)}</time></small>
    </div> : <p className="sq-data-note" role="status">{error === stock.symbol ? <>资料暂时无法读取 <button onClick={() => setRefresh(v => v + 1)}>重试</button></>
      : profile ? '暂缺带时间的报价，可查看基本资料' : '正在读取证券资料与行情…'}</p>}
    {expanded && <div className="sq-details"><dl>{fields.map(([key, value]) =>
      <div key={key}><dt>{key}</dt><dd>{value || '—'}</dd></div>)}</dl>
      {profile && <p>证券资料 · {profile.profile_source}{profile.profile_checked_at && <> · 核对日期 {quoteTime(profile.profile_checked_at).slice(0, 10)}</>}</p>}
    </div>}
  </section>
}
