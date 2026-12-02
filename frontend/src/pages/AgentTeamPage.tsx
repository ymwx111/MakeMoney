import { useEffect, useRef, useState } from 'react'
import type { CSSProperties, KeyboardEvent, ReactNode } from 'react'
import {
  ArrowUp, ArrowUpRight, AtSign, Bell, Briefcase, CheckCircle2, ChevronDown, Circle, CircleAlert,
  CandlestickChart, ChartNoAxesCombined, ClipboardList, Filter, FlaskConical, FolderOpen, LineChart, MessageSquare,
  PanelLeft, Pin, PinOff, Plus, Radar, ShieldCheck, Sparkles, Square, Trash2, TrendingUp, Users, Wrench, X,
} from 'lucide-react'
import {
  api, type TeamArtifact, type TeamCard, type TeamMessage, type TeamPlanEvent, type TeamRosterResponse,
  type TeamSession, type TeamSessionDetail, type ChartContext, type GuardianAccount, type TeamChatOptions,
} from '../api/client'
import { MarkdownView } from '../components/MarkdownView'
import { TeamArtifactDialog, TeamCards } from '../components/TeamCards'
import { WorkbenchDialog } from '../components/WorkbenchDialog'
import { secondaryButton } from '../components/workbenchStyles'
import { NAV_ITEMS, type RouteNavigate } from '../navigation'
import { EmptyResearchEvidence, ResearchEvidence, evidenceLabels, isResearchArtifact, type ResearchViewOptions } from '../components/ResearchEvidence'
import { asRecord, numberValue, type ResearchRow } from '../components/ResearchChart'
import { StockQuickLookup, StockQuickProfile, type QuickStock } from '../components/StockQuickLookup'
import { QuickPriceChart, type PriceRange } from '../components/QuickPriceChart'
import './AgentTeamPage.css'

interface AgentTeamPageProps {
  watchlistSymbols: Set<string>
  onOpenStock: (symbol: string) => void
  onNavigate: RouteNavigate
  onChanged: () => void | Promise<void>
}

type Task = TeamPlanEvent['tasks'][number] & { status: 'pending' | 'running' | 'done' | 'error'; summary?: string }

const agents = {
  manager: { name: '投研经理 · CIO', icon: Users, color: 'bg-blue-50 text-[#1D4ED8]' },
  tech_analyst: { name: '行情与技术专家', icon: LineChart, color: 'bg-slate-100 text-slate-700' },
  screener_agent: { name: '选股与排雷专家', icon: Filter, color: 'bg-amber-50 text-amber-800' },
  strategy_agent: { name: '策略与回测专家', icon: FlaskConical, color: 'bg-teal-50 text-teal-800' },
  risk_officer: { name: '多空与风控官', icon: ShieldCheck, color: 'bg-rose-50 text-rose-700' },
}

function agentMeta(role: string) {
  return agents[role as keyof typeof agents] ?? { name: role, icon: Users, color: 'bg-slate-100 text-slate-700' }
}

const toolNames: Record<string, string> = {
  get_stock_snapshot: '查询行情与技术指标', manage_watchlist: '处理自选股', screen_stocks: '筛选 A 股',
  run_backtest: '运行策略回测', get_portfolio_status: '检查账户与持仓', propose_trade: '风控检查与交易提案',
  daily: '读取日线和计算指标', compare: '对齐可比交易区间', strategy_draft: '整理策略条件',
  events: '查询已记录事项', portfolio: '核对持仓和风险资料', reminder: '整理提醒条件', holding: '整理持仓记录',
  explain: '解释概念', needs_symbol: '核对证券', needs_rules: '核对研究规则', evidence: '核对原工件',
}

const starters = [
  { icon: Radar, label: '看市场', prompt: '今天市场有哪些变化？' },
  { icon: CandlestickChart, label: '比较股票', prompt: '帮我比较贵州茅台和五粮液' },
  { icon: LineChart, label: '按日期看 K 线', prompt: '看贵州茅台 2024 年 1 月 1 日到 6 月 30 日的日 K，叠加 20 日均线。' },
  { icon: ShieldCheck, label: '查持仓', prompt: '我的持仓有哪些资料要核对？' },
]

const mentions = [
  { alias: '@行情专家', role: 'tech_analyst' }, { alias: '@选股专家', role: 'screener_agent' },
  { alias: '@策略专家', role: 'strategy_agent' }, { alias: '@风控官', role: 'risk_officer' },
]

const artifactTypes: Record<string, { label: string; icon: typeof LineChart }> = {
  stock_snapshot: { label: '行情快照', icon: LineChart },
  screener_result: { label: '历史筛选结果', icon: Filter },
  backtest_run: { label: '策略回测', icon: FlaskConical },
  trade_proposal: { label: '模拟交易提案', icon: Briefcase },
  monitor_rule: { label: '监控规则', icon: Bell },
  market_radar: { label: '市场雷达', icon: Radar },
}

const taskStates = {
  pending: { label: '待开始', icon: Circle, color: 'text-zinc-500' },
  running: { label: '进行中', icon: Circle, color: 'fill-blue-100 text-[#1D4ED8] motion-safe:animate-pulse' },
  done: { label: '已完成', icon: CheckCircle2, color: 'text-emerald-700' },
  error: { label: '未完成', icon: CircleAlert, color: 'text-red-700' },
}

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : '请求失败，请稍后重试'
}

function useResponsivePane(query: string) {
  const [open, setOpen] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const media = window.matchMedia(query)
    const update = () => setOpen(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [query])
  return [open, setOpen] as const
}

type LookupView = { stock: QuickStock; days: number; line?: boolean; open: boolean }
type SavedResearchView = Record<number, { pin?: number; lookup?: LookupView; selections?: Record<number, ChartContext>; options?: Record<number, ResearchViewOptions> }>
const viewStorageKey = 'makemoney:research-view'
const activeSessionStorageKey = 'makemoney:research-session'
const wideQuery = '(min-width: 1080px)'
const quickPicks: QuickStock[] = [
  { name: '贵州茅台', symbol: '600519' }, { name: '宁德时代', symbol: '300750' }, { name: '招商银行', symbol: '600036' },
]

function readSavedViews(): SavedResearchView {
  try { return JSON.parse(localStorage.getItem(viewStorageKey) ?? '{}') ?? {} }
  catch { return {} }
}

function roomPreference(sessionId?: number) {
  try {
    if (sessionId) localStorage.setItem(activeSessionStorageKey, String(sessionId))
    return Number(localStorage.getItem(activeSessionStorageKey)) || undefined
  } catch { return undefined }
}

function artifactTurn(artifact: TeamArtifact) {
  if (!isResearchArtifact(artifact)) return 0
  return numberValue(artifact.payload.turn_id ?? artifact.ref_id) ?? 0
}

function artifactScope(artifact: TeamArtifact) {
  const result = asRecord(artifact.payload.result ?? artifact.payload)
  const meta = asRecord(result.metadata ?? artifact.payload.metadata)
  return numberValue(artifact.payload.account_id ?? result.account_id ?? meta.account_id ?? asRecord(result.account).id)
}

function stockInArtifact(artifact?: TeamArtifact): QuickStock | undefined {
  if (!artifact) return
  const result = asRecord(artifact.payload.result ?? artifact.payload)
  const metadata = asRecord(result.metadata)
  const spec = asRecord(result.spec)
  const code = String(metadata.symbol ?? spec.symbol ?? result.symbol ?? '').match(/\d{6}/)?.[0]
  if (code) return { symbol: code, name: String(metadata.name ?? result.name ?? '') }
}

function stableMessages(messages: TeamMessage[], message: TeamMessage) {
  if (messages.some(item => item.id === message.id)) return messages
  const optimistic = message.sender_role === 'user' ? messages.findIndex(item => item.id < 0 && item.content === message.content) : -1
  if (optimistic < 0) return [...messages, message]
  return messages.map((item, index) => index === optimistic ? message : item)
}

const mentionAtCaret = /@([^\s@，。！？、,.!?]*)$/

function ChatMessage({ message, evidence, scopeHidden, onEvidence, onConfirm, onEvidenceSelection, ...actions }: {
  message: TeamMessage
  evidence: TeamArtifact[]
  scopeHidden: boolean
  onEvidence: (artifact: TeamArtifact) => void
  onConfirm: (artifact: TeamArtifact, values: ResearchRow) => Promise<ResearchRow>
  onEvidenceSelection: (artifact: TeamArtifact, selection: ChartContext) => void
  onInspect: (card: TeamCard) => void
} & AgentTeamPageProps) {
  const user = message.sender_role === 'user'
  const { icon: Icon, color } = agentMeta(message.sender_role)
  if (scopeHidden) return <article className="research-scope-message"><ShieldCheck size={16} /><p>{user ? '本轮提问' : '本轮回复'}已绑定账本。选择对应账本后查看。</p></article>
  const visibleCalls = user ? [] : message.tool_calls.filter(call => call.tool && call.summary)

  return (
    <article className={`flex min-w-0 ${user ? 'justify-end' : 'justify-start'}`}>
      <div className={`min-w-0 space-y-2 ${user ? 'max-w-[90%]' : 'w-full'}`}>
        <header className={`flex flex-wrap items-center gap-2 ${user ? 'justify-end' : ''}`}>
          {user ? <span className="text-xs font-semibold text-zinc-600">你</span> : (
            <span className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs font-semibold ${color}`}>
              <Icon size={14} strokeWidth={1.5} aria-hidden="true" /> {message.sender_name}
            </span>
          )}
          <time dateTime={message.created_at} className="font-num text-xs text-zinc-500">
            {new Date(message.created_at).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })}
          </time>
        </header>
        <div className={`space-y-3 rounded-xl border border-zinc-200 px-3.5 py-3 sm:px-4 ${user ? 'bg-[#EFF6FF]' : 'bg-white'}`}>
          <div className="font-num"><MarkdownView text={message.content.replace(/\bPAPER_MANUAL\b/g, '人工确认模拟账本')} /></div>
          {visibleCalls.length > 0 && (
            <div className="space-y-1.5">
              {visibleCalls.map((call, index) => (
                <details key={`${call.tool}-${index}`} className="group text-xs text-zinc-600">
                  <summary className="inline-flex max-w-full cursor-pointer list-none items-center gap-1.5 rounded-md border border-zinc-200 bg-slate-50 px-2 py-1.5 focus-visible:outline-2 focus-visible:outline-[#1D4ED8] [&::-webkit-details-marker]:hidden">
                    <Wrench size={13} strokeWidth={1.5} aria-hidden="true" /> {toolNames[call.tool] || call.tool}
                    <ChevronDown size={13} strokeWidth={1.5} className="group-open:rotate-180" aria-hidden="true" />
                  </summary>
                  <div className="mt-1 border-l border-zinc-200 px-2 py-1 leading-relaxed">
                    <p className="font-num whitespace-pre-wrap break-words">{call.summary}</p>
                  </div>
                </details>
              ))}
            </div>
          )}
          <TeamCards cards={message.cards} {...actions} />
          {!user && evidence.map((artifact) => {
            const metrics = asRecord(asRecord(artifact.payload.backtest).metrics)
            const peak = typeof metrics.drawdown_peak === 'string' ? metrics.drawdown_peak : undefined
            const trough = typeof metrics.drawdown_trough === 'string' ? metrics.drawdown_trough : undefined
            return <div key={artifact.id} className="research-turn-evidence">
            <button type="button" onClick={() => onEvidence(artifact)}><ChartNoAxesCombined size={16} />
              <span><strong>查看本轮图表</strong><small>{evidenceLabels[artifact.payload.kind] || '研究依据'} · {artifact.title}</small></span><ArrowUpRight size={15} />
            </button>
            <ResearchAction artifact={artifact} onConfirm={onConfirm} onNavigate={actions.onNavigate} />
            {typeof artifact.payload.selected_trade?.date === 'string' && <div className="research-inline-controls">
              <button type="button" className="research-secondary" onClick={() => onEvidenceSelection(artifact, { date: artifact.payload.selected_trade.date, metric: '成交记录' })}>定位成交 · {artifact.payload.selected_trade.date}</button>
            </div>}
            {peak && trough && <div className="research-inline-controls">
              <button type="button" className="research-secondary" onClick={() => onEvidenceSelection(artifact, { start_date: peak, end_date: trough, metric: '最大回撤' })}>最大回撤 · {peak} 至 {trough}</button>
            </div>}
            {Array.isArray(artifact.payload.highlights) && <div className="research-inline-controls">
              {artifact.payload.highlights.map((item: ResearchRow, index: number) => {
                const date = String(item.date ?? item.start_date ?? '')
                return date && <button key={index} type="button" className="research-secondary" onClick={() => onEvidenceSelection(artifact, item.end_date ? { start_date: date, end_date: String(item.end_date) } : { date })}>{String(item.label ?? date)}</button>
              })}
            </div>}
          </div>})}
        </div>
      </div>
    </article>
  )
}

function ResearchAction({ artifact, onConfirm, onNavigate }: {
  artifact: TeamArtifact
  onConfirm: (artifact: TeamArtifact, values: ResearchRow) => Promise<ResearchRow>
  onNavigate: RouteNavigate
}) {
  const payload = artifact.payload
  const result = asRecord(payload.result ?? payload)
  const kind = String(payload.kind ?? result.kind ?? '')
  const reminder = ['reminder', 'reminder_draft', 'reminder_preview'].includes(kind)
  const holding = ['holding', 'holding_draft', 'holding_preview'].includes(kind)
  const proposed = asRecord(result.reminder ?? result.holding ?? payload.action ?? result.action ?? result.rule ?? result.preview ?? result.draft)
  const preview = Object.keys(proposed).length ? proposed : result
  const [threshold, setThreshold] = useState(String(preview.threshold ?? ''))
  const [quantity, setQuantity] = useState(String(preview.quantity ?? ''))
  const [cost, setCost] = useState(String(preview.cost_price ?? preview.avg_cost ?? ''))
  const [pending, setPending] = useState(false)
  const [receipt, setReceipt] = useState<ResearchRow>(asRecord(payload.receipt ?? result.receipt))
  const [error, setError] = useState('')
  if ((holding && !Object.keys(proposed).length) || (kind === 'portfolio' && !asRecord(result.account).id)) return <div className="research-inline-controls">
    <button type="button" className="research-secondary" onClick={() => onNavigate({ tab: 'guardian-home' })}>打开持仓与导入<ArrowUpRight size={14} /></button>
  </div>
  if (!reminder && !holding && result.title === '本轮涉及的持仓') return <div className="research-inline-controls">
    <button type="button" className="research-secondary" onClick={() => onNavigate({ tab: 'guardian-home' })}>打开本地账本<ArrowUpRight size={14} /></button>
  </div>
  if ((!reminder && !holding) || !Object.keys(proposed).length) return null
  const ruleId = receipt.rule_id ?? payload.rule_id ?? result.rule_id
  const holdingId = receipt.holding_id ?? payload.holding_id ?? result.holding_id
  const changeRule = String(preview.rule_type ?? preview.type ?? '').includes('CHANGE')
  async function confirm() {
    setPending(true)
    setError('')
    try {
      setReceipt(await onConfirm(artifact, reminder ? { threshold: Number(threshold) } : {
        account_id: numberValue(asRecord(result.account).id) ?? undefined,
        quantity: Number(quantity), ...(cost.trim() ? { cost_price: Number(cost) } : {}),
      }))
    } catch (failure) {
      setError(errorMessage(failure))
    } finally {
      setPending(false)
    }
  }
  return <section className="research-action" aria-label={reminder ? '提醒预览' : '持仓记录预览'}>
    <div><strong>{reminder ? '确认提醒' : '确认持仓记录'}</strong><p>{String(preview.name ?? preview.symbol ?? '')}{preview.name && preview.symbol ? ` · ${preview.symbol}` : ''}</p></div>
    {!!(ruleId || holdingId || receipt.message) ? <p role="status">{ruleId ? `提醒已建立 · 规则 #${ruleId}` : holdingId ? `已记入本地账本 · #${holdingId}` : String(receipt.message)}</p> :
      <form onSubmit={event => { event.preventDefault(); void confirm() }}>
        {reminder ? <>
          <label>{changeRule ? '相对昨收涨跌幅（%）' : '触发阈值'}<input type="number" step="any" required value={threshold} onChange={event => setThreshold(event.target.value)} /></label>
          <p>生效后触发时仅提醒。</p>
        </> : <>
          <label>数量（股）<input type="number" min="1" required value={quantity} onChange={event => setQuantity(event.target.value)} /></label>
          <label>成本（元／股，可留空）<input type="number" min="0" step="any" value={cost} onChange={event => setCost(event.target.value)} /></label>
        </>}
        <button type="submit" className="research-primary" disabled={pending}>{pending ? '正在保存…' : reminder ? '确认并建立提醒' : '记入本地账本'}</button>
      </form>}
    {!!ruleId && <button type="button" className="research-secondary" onClick={() => onNavigate({ tab: 'monitor', monitorSubTab: 'rules' })}>查看提醒<ArrowUpRight size={14} /></button>}
    {!!holdingId && <button type="button" className="research-secondary" onClick={() => onNavigate({ tab: 'guardian-home', accountId: numberValue(receipt.account_id) ?? undefined })}>查看持仓<ArrowUpRight size={14} /></button>}
    {error && <p role="alert">{error}</p>}
  </section>
}

export function AgentTeamPage({ active, watchlistSymbols, onOpenStock, onNavigate, onChanged, accounts, unreadAlerts, statusControl, onMonitorChanged, onAccountsChanged, stockRequest, renderStockTools, watchlistStocks }: AgentTeamPageProps & {
  active: boolean
  accounts: GuardianAccount[]
  unreadAlerts: number
  statusControl: ReactNode
  onMonitorChanged: () => void
  onAccountsChanged: () => void | Promise<void>
  stockRequest?: QuickStock & { nonce: number }
  renderStockTools?: (symbol: string, accountId?: number, name?: string) => ReactNode
  watchlistStocks?: QuickStock[]
}) {
  const [opened, setOpened] = useState(active)
  const [roster, setRoster] = useState<TeamRosterResponse | null>(null)
  const [rosterError, setRosterError] = useState('')
  const [sessions, setSessions] = useState<TeamSession[]>([])
  const [room, setRoom] = useState<TeamSessionDetail | null>(null)
  const [sessionBusy, setSessionBusy] = useState(true)
  const [error, setError] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [activity, setActivity] = useState('')
  const [thought, setThought] = useState('')
  const [tasks, setTasks] = useState<Task[]>([])
  const [draft, setDraft] = useState('')
  const [mentionCaret, setMentionCaret] = useState<number | null>(null)
  const [mentionIndex, setMentionIndex] = useState(0)
  const [leftOpen, setLeftOpen] = useResponsivePane(wideQuery)
  const [wide] = useResponsivePane(wideQuery)
  const [analysisWidth, setAnalysisWidth] = useState(52)
  const [stockToolsOpen, setStockToolsOpen] = useState(false)
  const [quickRange, setQuickRange] = useState<PriceRange>()
  const [manualArtifactId, setManualArtifactId] = useState<number>()
  const [selectedAccountId, setSelectedAccountId] = useState<number>()
  const [chartContext, setChartContext] = useState<{ artifactId: number; context: ChartContext }>()
  const [views, setViews] = useState<SavedResearchView>(readSavedViews)
  const persistedViews = useRef(views)
  const [deleteTarget, setDeleteTarget] = useState<TeamSession | null>(null)
  const [selectedArtifact, setSelectedArtifact] = useState<{ card: TeamCard; createdAt?: string } | null>(null)
  const [recoverySessionId, setRecoverySessionId] = useState<number | null>(null)
  const operation = useRef<AbortController | null>(null)
  const stream = useRef<AbortController | null>(null)
  const nextLocalMessageId = useRef(-1)
  const messagesRef = useRef<HTMLDivElement>(null)
  const followMessages = useRef(true)
  const composer = useRef<HTMLTextAreaElement>(null)
  const evidenceHeader = useRef<HTMLHeadingElement>(null)
  const analysisScroll = useRef<HTMLDivElement>(null)
  const splitterOrigin = useRef<{ start: number; width: number; total: number }>()
  const handledStockRequest = useRef<number>()
  const queuedStock = useRef<QuickStock>()
  const lookupRevision = useRef(0)

  const canSend = !sessionBusy && !streaming
  const canCompose = canSend && recoverySessionId === null
  const canStop = streaming && !!stream.current && !stream.current.signal.aborted
  const activeSession = room?.session
  const viewId = activeSession?.id ?? 0
  const lookup = views[viewId]?.lookup
  const visibleStock = lookup?.open ? lookup.stock : undefined
  const research = (room?.artifacts ?? []).filter(isResearchArtifact)
  const latest = research.reduce<TeamArtifact | undefined>((previous, candidate) => !previous || artifactTurn(candidate) > artifactTurn(previous) || (artifactTurn(candidate) === artifactTurn(previous) && candidate.id > previous.id) ? candidate : previous, undefined)
  const pinnedId = activeSession ? views[activeSession.id]?.pin : undefined
  const current = research.find(artifact => artifact.id === (manualArtifactId ?? pinnedId)) ?? latest
  const activeScope = current ? artifactScope(current) : null
  const canOpenCurrent = activeScope === null || activeScope === selectedAccountId
  const artifactStock = canOpenCurrent ? stockInArtifact(current) : undefined
  const relatedStock = artifactStock ? [lookup?.stock, ...(watchlistStocks ?? []), ...quickPicks].find(stock => stock?.symbol === artifactStock.symbol && stock.name) ?? artifactStock : lookup?.stock
  const stockNote = current?.payload.kind === 'explanation' && canOpenCurrent ? artifactStock : undefined
  const preservedChart = stockNote && current && !visibleStock ? research.reduce<TeamArtifact | undefined>((candidate, item) => {
    const payload = asRecord(item.payload.result ?? item.payload)
    return item.id < current.id && (!candidate || item.id > candidate.id) && artifactScope(item) === activeScope &&
      stockInArtifact(item)?.symbol === stockNote.symbol && Array.isArray(payload.bars) && payload.bars.length ? item : candidate
  }, undefined) : undefined
  const legacyArtifacts = (room?.artifacts ?? []).filter(artifact => !isResearchArtifact(artifact))
  const mentionMatch = mentionCaret === null ? null : mentionAtCaret.exec(draft.slice(0, mentionCaret))
  const matchingMentions = mentionMatch ? mentions.filter(({ alias }) => alias.startsWith(mentionMatch[0])) : []
  const selectedMention = matchingMentions.length ? matchingMentions[mentionIndex % matchingMentions.length] : undefined
  const evidenceByMessage = new Map<number, TeamArtifact[]>()
  let turnId: number | undefined
  for (const message of room?.messages ?? []) {
    if (message.sender_role === 'user') turnId = message.id
    else if (message.sender_role === 'manager') {
      const savedTurn = message.tool_calls.find(call => call.turn_id != null)?.turn_id ?? turnId
      evidenceByMessage.set(message.id, research.filter(artifact => artifactTurn(artifact) === savedTurn))
    }
  }

  useEffect(() => {
    if (active) setOpened(true)
  }, [active])

  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    setRosterError('')
    api.getTeamRoster(controller.signal).then(setRoster).catch((err) => {
      if (!controller.signal.aborted) setRosterError(errorMessage(err))
    })
    return () => controller.abort()
  }, [active])

  useEffect(() => {
    if (!opened) return
    const controller = new AbortController()
    const { signal } = controller
    api.listTeamSessions(signal).then(async (items) => {
      if (signal.aborted) return
      setSessions(items)
      if (items.length) {
        const preferred = roomPreference()
        const chosen = items.find(item => item.id === preferred) ?? items[0]
        const saved = await api.getTeamSession(chosen.id, signal)
        if (!signal.aborted) setRoom(saved)
      }
    }).catch((err) => {
      if (!signal.aborted) setError(errorMessage(err))
    }).finally(() => {
      if (!signal.aborted) setSessionBusy(false)
    })
    return () => {
      controller.abort()
      operation.current?.abort()
      stream.current?.abort()
    }
  }, [opened])

  useEffect(() => {
    const pane = messagesRef.current
    if (active && pane && followMessages.current && room?.messages.length) pane.scrollTop = pane.scrollHeight
  }, [active, room?.messages, activity, streaming])

  useEffect(() => {
    if (activeSession?.id) roomPreference(activeSession.id)
  }, [activeSession?.id])

  useEffect(() => {
    if (analysisScroll.current) analysisScroll.current.scrollTop = 0
  }, [visibleStock?.symbol ?? current?.id, activeSession?.id])

  useEffect(() => {
    if (views === persistedViews.current) return
    try {
      const next = readSavedViews()
      const previous = persistedViews.current
      for (const key of Object.keys(previous)) if (!(key in views)) delete next[Number(key)]
      for (const key of Object.keys(views)) if (previous[Number(key)] !== views[Number(key)]) next[Number(key)] = views[Number(key)]
      localStorage.setItem(viewStorageKey, JSON.stringify(next))
    } catch { /* Browser storage is optional. */ }
    persistedViews.current = views
  }, [views])

  function showStock(stock: QuickStock) {
    if (sessionBusy) {
      queuedStock.current = stock
      return
    }
    lookupRevision.current++
    setStockToolsOpen(false)
    setChartContext(undefined)
    if (stock.symbol !== visibleStock?.symbol) setQuickRange(undefined)
    setManualArtifactId(undefined)
    setViews(previous => {
      const saved = previous[viewId]
      const prior = saved?.lookup?.stock.symbol === stock.symbol ? saved.lookup : undefined
      return { ...previous, [viewId]: { ...saved, pin: undefined, lookup: { stock, days: prior?.days ?? 60, line: prior?.line, open: true } } }
    })
    if (analysisScroll.current) analysisScroll.current.scrollTop = 0
  }

  useEffect(() => {
    if (!active || sessionBusy) return
    if (stockRequest && handledStockRequest.current !== stockRequest.nonce) {
      handledStockRequest.current = stockRequest.nonce
      showStock({ symbol: stockRequest.symbol, name: stockRequest.name })
    } else if (queuedStock.current) showStock(queuedStock.current)
    queuedStock.current = undefined
  }, [active, stockRequest, sessionBusy])

  function showResearch(id: number) {
    setViews(previous => {
      const saved = previous[id]
      if (!saved?.lookup?.open) return previous
      return { ...previous, [id]: { ...saved, lookup: { ...saved.lookup, open: false } } }
    })
    setStockToolsOpen(false)
    setQuickRange(undefined)
  }

  function enterRoom(next: TeamSessionDetail | null) {
    followMessages.current = true
    setRoom(next)
    setTasks([])
    setThought('')
    setDraft('')
    setChartContext(undefined)
    setManualArtifactId(undefined)
    setSelectedAccountId(undefined)
    lookupRevision.current++
    setQuickRange(undefined)
    setStockToolsOpen(false)
    setMentionCaret(null)
    setRecoverySessionId(null)
    if (!wide) setLeftOpen(false)
  }

  async function sessionAction(work: (signal: AbortSignal) => Promise<void>) {
    if (!canSend || operation.current) return
    const controller = new AbortController()
    operation.current = controller
    setSessionBusy(true)
    setError('')
    try {
      await work(controller.signal)
    } catch (err) {
      if (!controller.signal.aborted) setError(errorMessage(err))
    } finally {
      operation.current = null
      if (!controller.signal.aborted) setSessionBusy(false)
    }
  }

  function newSession() {
    return sessionAction(async (signal) => {
      const session = await api.createTeamSession(undefined, signal)
      setSessions((items) => [session, ...items])
      enterRoom({ session, messages: [], artifacts: [] })
    })
  }

  function selectSession(id: number) {
    if (id === activeSession?.id && id !== recoverySessionId) return
    return sessionAction(async (signal) => enterRoom(await api.getTeamSession(id, signal)))
  }

  function removeSession(session: TeamSession) {
    return sessionAction(async (signal) => {
      await api.deleteTeamSession(session.id, signal)
      setViews(previous => {
        const next = { ...previous }
        delete next[session.id]
        return next
      })
      setDeleteTarget(null)
      const remaining = sessions.filter(({ id }) => id !== session.id)
      setSessions(remaining)
      if (session.id !== activeSession?.id) return
      enterRoom(null)
      if (remaining.length) enterRoom(await api.getTeamSession(remaining[0].id, signal))
    })
  }

  async function send(text: string, options: TeamChatOptions = {}) {
    const message = text.trim()
    if (!message || !canCompose || operation.current) return
    const controller = new AbortController()
    const streamController = new AbortController()
    operation.current = controller
    stream.current = streamController
    const { signal } = controller
    const lastSavedMessageId = room?.messages.reduce((last, item) => Math.max(last, item.id), 0) ?? 0
    const attachedContext = chartContext
    const sentRevision = lookupRevision.current
    const requestOptions: TeamChatOptions = {
      workspace: true,
      account_id: selectedAccountId,
      ...(visibleStock && !attachedContext ? { focus_symbol: visibleStock.symbol, focus_days: lookup?.days, focus_range: quickRange } : {}),
      ...(!visibleStock && canOpenCurrent && current && current.id !== latest?.id ? { artifact_id: current.id } : {}),
      client_request_id: globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`,
      ...(attachedContext ? { artifact_id: attachedContext.artifactId, chart_context: attachedContext.context } : {}),
      ...options,
    }
    let id = activeSession?.id
    let completed = false
    let failure = ''
    const followArtifact = (artifact: TeamArtifact) => {
      if (id === undefined || lookupRevision.current !== sentRevision || !isResearchArtifact(artifact)) return
      if (visibleStock && artifact.payload.kind === 'explanation' && stockInArtifact(artifact)?.symbol === visibleStock.symbol) return
      showResearch(id)
    }
    setStreaming(true)
    setError('')
    setMentionCaret(null)
    setTasks([])
    setThought('')
    setManualArtifactId(undefined)
    setActivity('投研经理正在安排任务')

    try {
      let current = room
      if (!current) {
        const session = await api.createTeamSession(undefined, signal)
        current = { session, messages: [], artifacts: [] }
        id = session.id
        const newId = session.id
        setViews(previous => {
          if (!previous[0]) return previous
          const next = { ...previous, [newId]: previous[0] }
          delete next[0]
          return next
        })
        setSessions((items) => [session, ...items])
      }
      followMessages.current = true
      setRoom({ ...current, messages: [...current.messages, {
        id: nextLocalMessageId.current--, session_id: current.session.id, sender_role: 'user', sender_name: '用户',
        content: message, tool_calls: [], cards: [], created_at: new Date().toISOString(),
      }] })
      setDraft('')
      setChartContext(undefined)

      await api.streamTeamChat(current.session.id, message, (event, data) => {
        switch (event) {
          case 'status':
            setActivity(data.message)
            break
          case 'plan': {
            const plan: TeamPlanEvent = data
            setThought(plan.thought)
            setTasks(plan.tasks.map((task) => ({ ...task, status: 'pending' })))
            setActivity(plan.tasks.length ? '协作任务已安排' : '投研经理正在整理回复')
            break
          }
          case 'agent_start':
            setTasks((items) => items.map((task) => task.id === data.task_id ? { ...task, status: 'running' } : task))
            setActivity(`${data.name} · ${data.instruction}`)
            break
          case 'tool_call':
            setActivity(`${data.name} · ${toolNames[data.tool] || data.tool}`)
            break
          case 'tool_result':
            setTasks((items) => items.map((task) => task.id === data.task_id ? { ...task, status: data.error ? 'error' : 'done', summary: data.summary } : task))
            setActivity(`${data.name}正在整理结果`)
            if (!data.error && (data.tool === 'propose_trade' ||
              (data.tool === 'manage_watchlist' && ['add', 'remove'].includes(data.data?.action)))) onChanged()
            break
          case 'artifact':
            followArtifact(data as TeamArtifact)
            setRoom((previous) => previous && previous.session.id === id && !previous.artifacts.some(artifact => artifact.id === data.id)
              ? { ...previous, artifacts: [...previous.artifacts, data as TeamArtifact] } : previous)
            break
          case 'message':
            setRoom((previous) => previous && previous.session.id === id ? { ...previous, messages: stableMessages(previous.messages, data as TeamMessage) } : previous)
            if (data.sender_role !== 'user') setActivity('投研经理正在整理结论')
            break
          case 'error':
            failure = data.message || data.error || '本轮未完成。'
            break
          case 'done':
            completed = true
            break
        }
      }, streamController.signal, requestOptions)
      if (!completed && !streamController.signal.aborted) failure = '协作连接提前结束，请检查已保存的结果。'
    } catch (err) {
      if (!streamController.signal.aborted && !signal.aborted) failure = errorMessage(err)
    } finally {
      stream.current = null
      if (!signal.aborted && id !== undefined) {
        setActivity('正在同步会话记录')
        try {
          const saved = await api.getTeamSession(id, signal)
          if (!signal.aborted) {
            const newArtifact = saved.artifacts.reduce<TeamArtifact | undefined>((latest, item) => isResearchArtifact(item) &&
              artifactTurn(item) > lastSavedMessageId && (!latest || item.id > latest.id) ? item : latest, undefined)
            if (newArtifact) followArtifact(newArtifact)
            setRoom(saved)
            setSessions((items) => [saved.session, ...items.filter((session) => session.id !== saved.session.id)])
            if (!completed && !saved.messages.some((item) => item.id > lastSavedMessageId && item.sender_role === 'user' && item.content === message)) {
              setDraft(message)
              setChartContext(attachedContext)
            }
          }
        } catch (err) {
          if (!signal.aborted) {
            setRecoverySessionId(id)
            failure = [failure, `同步会话失败：${errorMessage(err)}`].filter(Boolean).join(' ')
          }
        }
      }
      operation.current = null
      if (!signal.aborted) {
        if (!id) { setDraft(message); setChartContext(attachedContext) }
        setStreaming(false)
        setActivity('')
        setError(failure)
        if (!completed) {
          const summary = streamController.signal.aborted ? '已停止协作' : '协作已中断'
          setTasks((items) => items.map((task) => task.status === 'running' || task.status === 'pending' ? { ...task, status: 'error', summary } : task))
        }
      }
    }
  }

  function focusComposer() {
    requestAnimationFrame(() => composer.current?.focus({ preventScroll: true }))
  }

  function setArtifactSelection(artifactId: number, selection?: ChartContext) {
    if (!activeSession) return
    const { id } = activeSession
    setViews(previous => {
      const selections = { ...previous[id]?.selections }
      if (selection) selections[artifactId] = selection
      else delete selections[artifactId]
      return { ...previous, [id]: { ...previous[id], selections } }
    })
  }

  function setArtifactOptions(artifactId: number, options: ResearchViewOptions) {
    if (!activeSession) return
    const { id } = activeSession
    setViews(previous => ({ ...previous, [id]: { ...previous[id], options: { ...previous[id]?.options, [artifactId]: options } } }))
  }

  function togglePin() {
    if (!activeSession || !current || !canOpenCurrent) return
    const { id } = activeSession
    const nextPin = pinnedId === current.id ? undefined : current.id
    setViews(previous => ({ ...previous, [id]: { ...previous[id], pin: nextPin } }))
    setManualArtifactId(undefined)
  }

  function resetFollow() {
    if (!activeSession) return
    const { id } = activeSession
    setViews(previous => ({ ...previous, [id]: { ...previous[id], pin: undefined } }))
    setManualArtifactId(undefined)
  }

  function revealEvidence(artifact: TeamArtifact) {
    lookupRevision.current++
    showResearch(viewId)
    setChartContext(undefined)
    setManualArtifactId(artifact.id)
    requestAnimationFrame(() => evidenceHeader.current?.focus({ preventScroll: true }))
  }

  function editPrompt(value: string, context?: { artifactId: number; context: ChartContext }) {
    if (!canCompose) return
    if (context) setDraft(previous => previous.trim() ? `${previous.trimEnd()}\n${value}` : value)
    else setDraft(value)
    setChartContext(context)
    setMentionCaret(null)
    focusComposer()
  }

  function askFromChart(artifact: TeamArtifact, context: ChartContext, symbol?: string) {
    const range = [context.date, context.start_date, context.end_date].filter(Boolean).join(' 至 ')
    const scope = [symbol, range, context.metric].filter(Boolean).join(' · ')
    const prompt = scope ? `请分析 ${scope}：` : '请基于这轮数据分析：'
    editPrompt(prompt, { artifactId: artifact.id, context })
  }

  function renderEvidence(artifact: TeamArtifact) {
    return <ResearchEvidence key={artifact.id} artifact={artifact} selection={views[viewId]?.selections?.[artifact.id]} options={views[viewId]?.options?.[artifact.id]}
      onSelection={selection => setArtifactSelection(artifact.id, selection)} onOptions={options => setArtifactOptions(artifact.id, options)}
      onAsk={(context, symbol) => askFromChart(artifact, context, symbol)} busy={!canCompose}
      onRun={spec => { void send('按更新后的规则检验结果。', { artifact_id: artifact.id, run_spec: spec, chart_context: undefined }) }} />
  }

  async function confirmAction(artifact: TeamArtifact, values: ResearchRow) {
    const scope = artifactScope(artifact)
    if (scope !== null && scope !== selectedAccountId) throw new Error('请选择草稿对应的账本。')
    const receipt = await api.confirmResearchAction(artifact.session_id, artifact.id, values)
    setRoom(previous => previous?.session.id === artifact.session_id ? {
      ...previous, artifacts: previous.artifacts.map(item => item.id === artifact.id ? { ...item, payload: { ...item.payload, receipt } } : item),
    } : previous)
    if (receipt.rule_id) onMonitorChanged()
    if (receipt.holding_id) void onAccountsChanged()
    return receipt
  }

  function insertMention(alias: string) {
    const input = composer.current
    if (!input || !canCompose) return
    const { selectionStart, selectionEnd } = input
    const prefix = draft.slice(0, selectionStart)
    const partial = selectionStart === selectionEnd ? mentionAtCaret.exec(prefix) : null
    const before = partial ? prefix.slice(0, partial.index) : prefix
    const separator = before && !/\s$/.test(before) && !partial ? ' ' : ''
    const inserted = `${before}${separator}${alias} `
    setDraft(`${inserted}${draft.slice(selectionEnd)}`)
    setMentionCaret(null)
    requestAnimationFrame(() => {
      input.focus()
      input.setSelectionRange(inserted.length, inserted.length)
    })
  }

  function handleComposerKey(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return
    if (selectedMention && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
      event.preventDefault()
      setMentionIndex((index) => (index + matchingMentions.length + (event.key === 'ArrowDown' ? 1 : -1)) % matchingMentions.length)
    } else if (selectedMention && event.key === 'Escape') {
      event.preventDefault()
      setMentionCaret(null)
    } else if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      if (selectedMention) insertMention(selectedMention.alias)
      else void send(draft)
    }
  }

  function openArtifact(artifact: TeamArtifact) {
    const data = { ...artifact.payload }
    if (artifact.artifact_type === 'stock_snapshot' && !data.symbol) data.symbol = artifact.ref_id
    if (artifact.artifact_type === 'backtest_run') data.run_id = Number(data.run_id || artifact.ref_id)
    if (artifact.artifact_type === 'trade_proposal' && !data.id) data.id = Number(artifact.ref_id)
    setSelectedArtifact({
      card: { type: artifact.artifact_type, title: artifact.title, data },
      createdAt: artifact.created_at,
    })
  }

  return (
    <section aria-label="MakeMoney 投资工作台"
      className={`research-shell ${leftOpen ? 'has-navigation' : ''}`}
      style={{ '--analysis-share': `${analysisWidth}%` } as CSSProperties}>
      {active && selectedArtifact && <TeamArtifactDialog {...selectedArtifact} watchlistSymbols={watchlistSymbols}
        onOpenStock={onOpenStock} onNavigate={onNavigate} onChanged={onChanged} onClose={() => setSelectedArtifact(null)} />}
      {active && deleteTarget && (
        <WorkbenchDialog title="删除投研会话" busy={sessionBusy} error={error} onClose={() => { setDeleteTarget(null); setError('') }}>
          <p className="break-words text-sm text-zinc-700">删除「{deleteTarget.title}」及其对话记录？</p>
          <div className="mt-4 flex flex-wrap justify-end gap-2">
            <button type="button" className={secondaryButton} disabled={sessionBusy} onClick={() => { setDeleteTarget(null); setError('') }}>取消</button>
            <button type="button" className={`${secondaryButton} border-red-200 text-red-700 hover:bg-red-50`} disabled={sessionBusy} onClick={() => void removeSession(deleteTarget)}>删除会话</button>
          </div>
        </WorkbenchDialog>
      )}

      {leftOpen && <>
        <button type="button" className="research-nav-backdrop" aria-label="关闭会话侧栏" onClick={() => setLeftOpen(false)} />
        <aside id="team-sessions" aria-label="会话与工作台导航" className="research-navigation">
          <div className="research-brand">
            <span className="research-brand-mark"><TrendingUp size={19} strokeWidth={2.1} aria-hidden="true" /></span>
            <span><strong>MakeMoney</strong><small>投资工作台</small></span>
            <button className="research-icon research-mobile-close" type="button" onClick={() => setLeftOpen(false)} aria-label="关闭会话侧栏"><X size={19} /></button>
          </div>
          <button className="research-new" type="button" onClick={() => void newSession()} disabled={!canSend}><Plus size={17} />新建对话</button>
          <nav aria-label="工作台导航" className="research-nav-items">
            {NAV_ITEMS.map(({ id, icon: Icon, label }) => <button key={id} type="button" aria-current={id === 'assistant' ? 'page' : undefined} onClick={() => {
              if (id === 'assistant') focusComposer()
              else onNavigate({ tab: id })
              if (!wide) setLeftOpen(false)
            }}><Icon size={18} strokeWidth={1.7} /><span>{label}</span>{id === 'monitor' && unreadAlerts > 0 && <small>{unreadAlerts}</small>}</button>)}
          </nav>
          <div className="research-history">
            <h2>最近对话</h2>
            <ul>
              {sessions.map(session => <li key={session.id} data-current={session.id === activeSession?.id || undefined}>
                <button type="button" title={session.title} aria-current={session.id === activeSession?.id || undefined} disabled={!canSend} onClick={() => void selectSession(session.id)}><MessageSquare size={15} strokeWidth={1.6} /><span>{session.title}</span></button>
                <button type="button" aria-label={`删除会话 ${session.title}`} className="research-delete" disabled={!canSend} onClick={() => { setError(''); setDeleteTarget(session) }}><Trash2 size={14} /></button>
              </li>)}
              {!sessions.length && <li className="research-history-empty">{sessionBusy ? '正在载入…' : '还没有历史对话'}</li>}
            </ul>
          </div>
          <details className="research-roster">
            <summary><Users size={16} strokeWidth={1.6} />投研团队<ChevronDown size={14} className="research-chevron" /></summary>
            {roster ? <ul>{Object.entries(roster.roster).map(([role, member]) => {
              const alias = role !== 'manager' ? member.aliases[0] : undefined
              const { icon: Icon } = agentMeta(role)
              return <li key={role}><button type="button" disabled={!alias || !canCompose} onClick={() => {
                if (alias) insertMention(alias)
                if (!wide) setLeftOpen(false)
              }}><Icon size={15} />{member.name}</button></li>
            })}</ul> : <p>{rosterError || '正在载入成员…'}</p>}
          </details>
          <div className="research-nav-footer"><span className="research-local-dot" />会话保存在本机</div>
        </aside>
      </>}

      <header className="research-topbar">
        <button type="button" className="research-icon" aria-label={leftOpen ? '收起工作台导航' : '打开工作台导航'} aria-expanded={leftOpen}
          aria-controls={leftOpen ? 'team-sessions' : undefined} onClick={() => setLeftOpen(!leftOpen)}><PanelLeft size={19} strokeWidth={1.6} /></button>
        <span className="research-top-title"><strong>投资助手</strong>{activeSession?.title && !!room?.messages.length && <small title={activeSession.title}>{activeSession.title}</small>}</span>
        <div className="research-top-lookup"><StockQuickLookup onSelect={showStock} /></div>
        <span className="research-top-status">{statusControl}</span>
        <button type="button" className="research-icon research-quick-new" aria-label="新建对话" disabled={!canSend} onClick={() => void newSession()}><Plus size={19} /></button>
      </header>

      <div className="research-workarea">
        <main aria-label="投资助手对话" className="research-chat">
          <div className="research-chat-heading"><MessageSquare size={17} />投研对话</div>
          <div ref={messagesRef} onScroll={(event) => {
            const pane = event.currentTarget
            if (pane.clientHeight > 0) followMessages.current = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 80
          }} className="research-chat-scroll">
            {room?.messages.length ? (
              <div className="research-conversation" aria-live="polite">
                {room.messages.map(message => {
                  const evidence = evidenceByMessage.get(message.id) ?? []
                  const explicitAccount = message.tool_calls.find(call => call.account_id != null)?.account_id
                  const hidden = (explicitAccount != null && explicitAccount !== selectedAccountId) ||
                    evidence.some(artifact => artifactScope(artifact) !== null && artifactScope(artifact) !== selectedAccountId)
                  return <ChatMessage key={message.id} message={message} evidence={evidence} scopeHidden={hidden}
                    watchlistSymbols={watchlistSymbols} onOpenStock={onOpenStock} onNavigate={onNavigate} onChanged={onChanged}
                    onEvidence={revealEvidence} onConfirm={confirmAction} onEvidenceSelection={(artifact, selection) => {
                      setArtifactSelection(artifact.id, selection)
                      revealEvidence(artifact)
                    }} onInspect={card => setSelectedArtifact({ card })} />
                })}
              </div>
            ) : sessionBusy ? (
              <div className="research-chat-loading" role="status"><span className="research-local-dot" />正在载入对话…</div>
            ) : (
              <div className="research-hello">
                <span className="research-hello-icon"><Sparkles size={27} strokeWidth={1.65} /></span>
                <h1>{visibleStock ? `聊聊${visibleStock.name || visibleStock.symbol}` : '今天想研究什么？'}</h1>
                <p>{visibleStock ? '这只股票已带入对话，可以直接追问它的走势。' : '直接提问，或输入股票代码、简称查看行情。'}</p>
                <div className="research-starters" aria-label="可编辑的提问示例">
                  {(visibleStock ? [
                    { icon: LineChart, label: '分析走势', prompt: '这只股票最近走势如何？' },
                    { icon: FlaskConical, label: '检验策略', prompt: '检验这只股票收盘突破此前 20 日最高价后的表现。' },
                  ] : starters).map(({ icon: Icon, label, prompt }) => <button key={prompt} type="button" disabled={!canCompose} onClick={() => editPrompt(prompt)}>
                    <span className="research-starter-icon"><Icon size={17} strokeWidth={1.7} /></span>
                    <span><strong>{label}</strong><small>{prompt}</small></span><ArrowUpRight size={15} />
                  </button>)}
                </div>
              </div>
            )}
          </div>

          <div className="research-composer-area">
            {streaming && <div role="status" className="research-activity"><span className="research-local-dot" /><span>{activity}</span></div>}
            {(error || recoverySessionId !== null) && !deleteTarget && <div className="research-chat-error">
              {error && <p role="alert">{error}</p>}
              {recoverySessionId !== null && <button type="button" className={secondaryButton} disabled={sessionBusy} onClick={() => void selectSession(recoverySessionId)}>重新读取会话</button>}
            </div>}
            <form onSubmit={event => { event.preventDefault(); void send(draft) }} className="research-composer">
              <label htmlFor="team-composer" className="sr-only">问投资助手</label>
              {visibleStock && <div className="research-attachment"><CandlestickChart size={14} />
                <span>正在研究 {[visibleStock.name, visibleStock.symbol].filter(Boolean).join(' · ')}</span>
                <button type="button" className="research-icon" aria-label="结束股票快查" onClick={() => { lookupRevision.current++; showResearch(viewId) }}><X size={13} /></button>
              </div>}
              {chartContext && <div className="research-attachment"><ChartNoAxesCombined size={14} />
                <span>已引用图表{chartContext.context.date || chartContext.context.start_date ? ` · ${[chartContext.context.date, chartContext.context.start_date, chartContext.context.end_date].filter(Boolean).join(' 至 ')}` : ''}</span>
                <button type="button" className="research-icon" aria-label="移除图表引用" onClick={() => setChartContext(undefined)}><X size={13} /></button>
              </div>}
              <div className="research-compose-input">
                {selectedMention && <ul id="team-mentions" role="listbox" aria-label="指定投研成员" className="research-mention-list" onMouseDown={event => event.preventDefault()}>
                  {matchingMentions.map(({ alias, role }) => <li key={alias} role="presentation">
                    <button id={`team-mention-${role}`} type="button" role="option" aria-selected={selectedMention.alias === alias} tabIndex={-1} onClick={() => insertMention(alias)}><AtSign size={15} />{alias.slice(1)}</button>
                  </li>)}
                </ul>}
                <textarea id="team-composer" ref={composer} rows={3} readOnly={!canCompose} aria-disabled={!canCompose} value={draft}
                  aria-autocomplete="list" aria-controls={selectedMention ? 'team-mentions' : undefined}
                  aria-activedescendant={selectedMention ? `team-mention-${selectedMention.role}` : undefined}
                  placeholder={visibleStock ? `问问${visibleStock.name || visibleStock.symbol}…` : '问投资助手…'} onChange={event => {
                    setDraft(event.target.value)
                    setMentionCaret(event.target.selectionStart)
                    setMentionIndex(0)
                  }} onSelect={event => setMentionCaret(event.currentTarget.selectionStart)} onBlur={() => setMentionCaret(null)} onKeyDown={handleComposerKey} />
                {streaming ? <button type="button" className="research-send research-stop" aria-label="停止" disabled={!canStop}
                  onClick={() => { stream.current?.abort(); setActivity('正在停止协作') }}><Square size={15} /></button>
                  : <button type="submit" className="research-send" aria-label="发送" disabled={!draft.trim() || !canCompose}><ArrowUp size={21} strokeWidth={2} /></button>}
              </div>
              <div className="research-composer-tools">
                {accounts.length > 0 && <label className="research-account"><Briefcase size={15} />
                  <select aria-label="选择用于本会话的账本" value={selectedAccountId ?? ''} onChange={event => {
                    setSelectedAccountId(Number(event.target.value) || undefined)
                    if (chartContext && room?.artifacts.some(artifact => artifact.id === chartContext.artifactId && artifactScope(artifact) !== null)) setChartContext(undefined)
                  }}>
                    <option value="">选择账本</option>{accounts.map(account => <option key={account.id} value={account.id}>{account.name}</option>)}
                  </select>
                </label>}
                <button type="button" disabled={!canCompose} className="research-mention-trigger" onClick={() => {
                  const next = draft && !/\s$/.test(draft) ? `${draft} @` : `${draft}@`
                  setDraft(next)
                  composer.current?.focus()
                  setMentionCaret(next.length)
                }}><AtSign size={15} />指定成员</button>
                <span className="research-enter-hint">Enter 发送 · Shift+Enter 换行</span>
              </div>
            </form>
          </div>
        </main>

        {wide && <div role="separator" className="research-splitter" tabIndex={0} aria-label="调整分析区宽度" aria-orientation="vertical"
          aria-valuemin={34} aria-valuemax={65} aria-valuenow={analysisWidth} onKeyDown={event => {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
            event.preventDefault()
            setAnalysisWidth(width => event.key === 'Home' ? 34 : event.key === 'End' ? 65 : Math.max(34, Math.min(65, width + (event.key === 'ArrowLeft' ? 3 : -3))))
          }} onPointerDown={event => {
            splitterOrigin.current = { start: event.clientX, width: analysisWidth, total: event.currentTarget.parentElement?.clientWidth ?? 1 }
            event.currentTarget.setPointerCapture(event.pointerId)
          }} onPointerMove={event => {
            const origin = splitterOrigin.current
            if (origin) setAnalysisWidth(Math.round(Math.max(34, Math.min(65, origin.width + (origin.start - event.clientX) / origin.total * 100))))
          }} onPointerUp={() => { splitterOrigin.current = undefined }} onLostPointerCapture={() => { splitterOrigin.current = undefined }} />}

        <aside aria-label="分析看板" className="research-analysis">
          <header className="research-analysis-top">
            <div><span className="research-analysis-mark"><ChartNoAxesCombined size={19} strokeWidth={1.7} /></span><h2 ref={evidenceHeader} tabIndex={-1}>分析看板</h2></div>
            <span className="research-follow-label"><span className="research-local-dot" />{visibleStock ? '个股快查' : pinnedId ? '已固定' : manualArtifactId && current?.id !== latest?.id ? '历史图表' : '跟随对话'}</span>
            {visibleStock && current && <button type="button" className="research-board-link" onClick={() => revealEvidence(current)}>本轮分析<ArrowUpRight size={14} /></button>}
            {!visibleStock && relatedStock && <button type="button" className="research-board-link" onClick={() => showStock(relatedStock)}>{relatedStock.name || relatedStock.symbol}资料<ArrowUpRight size={14} /></button>}
            {!visibleStock && current && canOpenCurrent && <button type="button" title={pinnedId === current.id ? '取消固定' : '固定此图'} aria-label={pinnedId === current.id ? '取消固定' : '固定此图'} aria-pressed={pinnedId === current.id} className="research-icon" onClick={togglePin}>
              {pinnedId === current.id ? <PinOff size={17} /> : <Pin size={17} />}
            </button>}
          </header>
          <div ref={analysisScroll} className="research-analysis-scroll">
            {!visibleStock && (pinnedId || manualArtifactId) && current?.id !== latest?.id && <div className="research-follow-notice"><span>有更新的看板</span><button type="button" className="research-secondary" onClick={resetFollow}>恢复自动跟随<ArrowUpRight size={14} /></button></div>}
            {visibleStock && lookup ? <div className="research-quick-stock">
              <StockQuickProfile key={visibleStock.symbol} stock={visibleStock} />
              <QuickPriceChart key={`${visibleStock.symbol}-${lookup.days}`} symbol={visibleStock.symbol} days={lookup.days} line={Boolean(lookup.line)}
                onLine={line => setViews(previous => ({ ...previous, [viewId]: { ...previous[viewId], lookup: { ...lookup, line } } }))}
                onDays={days => {
                  if (days === lookup.days) return
                  setQuickRange(undefined)
                  setViews(previous => ({ ...previous, [viewId]: { ...previous[viewId], lookup: { ...lookup, days } } }))
                }} onRange={setQuickRange} onAsk={editPrompt} busy={!canCompose} />
              {current && stockNote?.symbol === visibleStock.symbol && renderEvidence(current)}
              {renderStockTools && <section className="quick-stock-tools">
                <button type="button" className="research-board-tools" aria-expanded={stockToolsOpen} onClick={() => setStockToolsOpen(!stockToolsOpen)}><Wrench size={16} />深度研究与工具<ChevronDown size={15} /></button>
                {stockToolsOpen && renderStockTools(visibleStock.symbol, selectedAccountId, visibleStock.name)}
              </section>}
            </div> : current && canOpenCurrent ? <>
              {preservedChart && renderEvidence(preservedChart)}
              {renderEvidence(current)}
            </> : current ?
                <section className="research-scope"><ShieldCheck size={25} /><h2>请选择对应账本</h2><p>这份资料需要使用生成它的账本。</p>
                  <button type="button" className="research-primary" onClick={() => focusComposer()}>回到对话</button>
                </section> : <EmptyResearchEvidence onPrompt={editPrompt} loading={streaming} onStock={showStock}
                  stocks={watchlistStocks?.length ? watchlistStocks.slice(0, 5) : quickPicks} hasWatchlist={Boolean(watchlistStocks?.length)} />}
            {Boolean(tasks.length || thought || legacyArtifacts.length) && <details className="research-legacy"><summary><ClipboardList size={16} />任务与历史产物</summary>
              {thought && <p>{thought}</p>}
              {tasks.map(task => {
                const { icon: Icon, color, label } = taskStates[task.status]
                return <div className="research-legacy-task" key={task.id}><Icon size={15} className={color} /><span><strong>{roster?.roster[task.agent]?.name || agentMeta(task.agent).name} · {label}</strong><small>{task.summary || task.instruction}</small></span></div>
              })}
              {legacyArtifacts.map(artifact => {
                const type = artifactTypes[artifact.artifact_type]
                const Icon = type?.icon || FolderOpen
                return <button type="button" className="research-legacy-artifact" key={artifact.id} disabled={!type} onClick={() => openArtifact(artifact)}><Icon size={16} />{artifact.title}<ArrowUpRight size={14} /></button>
              })}
            </details>}
          </div>
        </aside>
      </div>
    </section>
  )
}
