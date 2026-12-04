import { Fragment, lazy, Suspense, useEffect, useRef, useState } from 'react'
import type { CSSProperties, KeyboardEvent, MutableRefObject, ReactNode } from 'react'
import { createPortal } from 'react-dom'
import {
  ArrowUp, ArrowUpRight, AtSign, Bell, Briefcase, CheckCircle2, ChevronDown, ChevronLeft, ChevronRight, Circle, CircleAlert,
  CandlestickChart, ChartNoAxesCombined, ClipboardList, Filter, FlaskConical, FolderOpen, LineChart,
  Maximize2, Minimize2, Pin, PinOff, Radar, ShieldCheck, Sparkles, Square, TrendingUp, Users, Wrench, X,
} from 'lucide-react'
import {
  api, isCloudMode, type ExecutionStatus, type MonitorStatus, type AgentTeamsStatus, type TeamArtifact, type TeamCard, type TeamMessage, type TeamPlanEvent, type TeamRosterResponse,
  type TeamSession, type TeamSessionDetail, type ChartContext, type GuardianAccount, type GuardianTodayResponse, type LiveQuoteTick, type LiveQuotesResponse, type TeamChatOptions,
} from '../api/client'
import { cloudLlmUpdated, cloudStoragePrefix, isCloudLlmConfigured } from '../api/cloudStore'
import { MarkdownView } from '../components/MarkdownView'
import { TeamArtifactDialog, TeamCards } from '../components/TeamCards'
import { WorkbenchDialog } from '../components/WorkbenchDialog'
import { secondaryButton } from '../components/workbenchStyles'
import type { RouteNavigate } from '../navigation'
import { ResearchEvidence, evidenceLabels, isResearchArtifact, type ResearchViewOptions } from '../components/ResearchEvidence'
import { asRecord, numberValue, type ResearchRow } from '../components/ResearchChart'
import { StockQuickLookup, StockQuickProfile, type QuickStock } from '../components/StockQuickLookup'
import { defaultChartPeriod, QuickPriceChart, type ChartPeriod, type PriceRange } from '../components/QuickPriceChart'
import { MarketOverviewCard } from '../components/MarketOverviewCard'
import { TodayHoldingRisk, useTodayEvents } from '../components/TodayPulsePanel'
import { humanizeStatusText } from '../humanize'
import './AgentTeamPage.css'

const MyStocksPanel = lazy(() => import('./MyStocksPage').then(module => ({ default: module.MyStocksPanel })))

export interface TeamSessionSidebarState {
  sessions: TeamSession[]
  activeSessionId?: number
  activeTitle?: string
  busy: boolean
}

export interface AgentTeamActions {
  newSession: () => void
  selectSession: (id: number) => void
  requestDeleteSession: (session: TeamSession) => void
}

interface AgentTeamPageProps {
  watchlistSymbols: Set<string>
  onOpenStock: (symbol: string) => void
  onNavigate: RouteNavigate
  onChanged: () => void | Promise<void>
  actionsRef?: MutableRefObject<AgentTeamActions | null>
  onSessionsChange?: (state: TeamSessionSidebarState) => void
}

type Task = TeamPlanEvent['tasks'][number] & { status: 'pending' | 'running' | 'done' | 'error'; summary?: string }

const agents = {
  manager: { name: '投研经理', icon: Users, color: 'bg-blue-50 text-[#1D4ED8]' },
  tech_analyst: { name: '行情与技术专家', icon: LineChart, color: 'bg-slate-100 text-slate-700' },
  screener_agent: { name: '选股与风险专家', icon: Filter, color: 'bg-amber-50 text-amber-800' },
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
  lookup_stock: '检索证券', get_live_quote: '读取实时行情', get_intraday_chart: '查看分时走势',
  get_daily_bars_and_stats: '读取日线与区间统计', compare_stocks: '比较证券', run_event_study: '运行事件研究',
  run_strategy_backtest: '运行策略回测', get_market_radar: '读取市场雷达', get_stock_risk_and_news: '核对风险与资讯',
  get_portfolio_and_journal: '核对持仓与投研日志', draft_action: '生成工作台操作草稿',
  present_canvas_view: '生成结构化画布视图',
}

const starters = [
  { icon: Radar, label: '看市场', prompt: '今天市场有哪些变化？' },
  { icon: CandlestickChart, label: '比较股票', prompt: '帮我比较贵州茅台和五粮液' },
  { icon: LineChart, label: '按日期看 K 线', prompt: '看贵州茅台 2024 年 1 月 1 日到 6 月 30 日的日 K，叠加 20 日均线。' },
  { icon: ShieldCheck, label: '查持仓', prompt: '我的持仓有哪些资料要核对？' },
]

const offlineMentions = [
  { alias: '@行情专家', role: 'tech_analyst' }, { alias: '@选股专家', role: 'screener_agent' },
  { alias: '@策略专家', role: 'strategy_agent' }, { alias: '@风控官', role: 'risk_officer' },
]

const agentTeamsMentions = [
  { alias: '@行情分析师', role: 'market-analyst' }, { alias: '@量化研究员', role: 'quant-researcher' },
  { alias: '@风控与持仓顾问', role: 'risk-portfolio-advisor' },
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
  return error instanceof Error ? humanizeStatusText(error.message) : '请求失败，请稍后重试'
}

function useMediaMatch(query: string) {
  const [matches, setMatches] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const media = window.matchMedia(query)
    const update = () => setMatches(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [query])
  return matches
}

type CanvasLayout = 'closed' | 'split' | 'full'
type CanvasMode = 'live' | 'lookup'
type MonitorTab = 'market' | 'holdings' | 'alerts'
export type PortfolioRequest = {
  tab: Exclude<MonitorTab, 'market'>
  symbol?: string
  protection?: boolean
  armed?: boolean
  nonce: number
}

const monitorTitles = { market: 'A 股大盘', holdings: '我的持仓', alerts: '提醒与规则' }
const monitorTabs: MonitorTab[] = ['market', 'holdings', 'alerts']
type IndependentLookup = { stock: QuickStock; period: ChartPeriod; line: boolean }
type SavedResearchView = Record<number, { pin?: number; selections?: Record<number, ChartContext>; options?: Record<number, ResearchViewOptions> }>
const researchStoragePrefix = isCloudMode ? cloudStoragePrefix : 'makemoney:'
const viewStorageKey = researchStoragePrefix + 'research-view'
const activeSessionStorageKey = researchStoragePrefix + 'research-session'
const canvasLayoutStorageKey = researchStoragePrefix + 'canvas-layout'
const lookupStorageKey = researchStoragePrefix + 'lookup-stock'
const wideQuery = '(min-width: 1080px)'

function readCanvasLayout(): CanvasLayout {
  try {
    const value = localStorage.getItem(canvasLayoutStorageKey)
    if (value === 'closed' || value === 'split' || value === 'full') return value
  } catch { /* Browser storage is optional. */ }
  return 'split'
}

function readSavedLookup(): IndependentLookup | null {
  try {
    const saved = JSON.parse(localStorage.getItem(lookupStorageKey) ?? 'null') as Partial<IndependentLookup> | null
    if (typeof saved?.stock?.symbol !== 'string' || !/^\d{6}$/.test(saved.stock.symbol)) return null
    const { stock, period } = saved
    return {
      stock: { symbol: stock.symbol, name: typeof stock.name === 'string' ? stock.name : '' },
      period: period && ['1d', '5d', 20, 60, 120, 250].includes(period) ? period : defaultChartPeriod(),
      line: saved.line === true,
    }
  } catch { return null }
}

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
          {user ? <span className="text-[13px] font-semibold text-zinc-600">你</span> : (
            <span className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[13px] font-semibold ${color}`}>
            <Icon size={14} strokeWidth={1.5} aria-hidden="true" /> {humanizeStatusText(message.sender_name)}
            </span>
          )}
          <time dateTime={message.created_at} className="font-num text-[13px] text-zinc-500">
            {new Date(message.created_at).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })}
          </time>
        </header>
        <div className={`research-message space-y-3 rounded-xl border border-zinc-200 ${user ? 'bg-[#EFF6FF]' : 'bg-white'}`}>
          <div className="research-message-prose"><MarkdownView text={user ? message.content : humanizeStatusText(message.content.replace(/\bPAPER_MANUAL\b/g, '人工确认模拟账本'))} /></div>
          {visibleCalls.length > 0 && (
            <div className="space-y-1.5">
              {visibleCalls.map((call, index) => (
                <details key={`${call.tool}-${index}`} className="group text-[13px] text-zinc-600">
                  <summary className="inline-flex max-w-full cursor-pointer list-none items-center gap-1.5 rounded-md border border-zinc-200 bg-slate-50 px-2 py-1.5 focus-visible:outline-2 focus-visible:outline-[#1D4ED8] [&::-webkit-details-marker]:hidden">
                    <Wrench size={13} strokeWidth={1.5} aria-hidden="true" /> {toolNames[call.tool] || '研究工具'}
                    <ChevronDown size={13} strokeWidth={1.5} className="group-open:rotate-180" aria-hidden="true" />
                  </summary>
                  <div className="mt-1 border-l border-zinc-200 px-2 py-1 leading-relaxed">
                    <p className="font-num whitespace-pre-wrap break-words">{humanizeStatusText(call.summary)}</p>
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
            {artifact.payload.mcp_tool !== 'draft_action' && <ResearchAction artifact={artifact} onConfirm={onConfirm} onNavigate={actions.onNavigate} />}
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
          {typeof preview.note === 'string' && preview.note && <p>{preview.note}</p>}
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

export function AgentTeamPage({ active, actionsRef, onSessionsChange, watchlistSymbols, onOpenStock, onNavigate, onChanged, accounts, accountId, onAccountChange, today, liveToday, todayError, onTodayChanged, onAccountsChanged, stockRequest, renderStockTools, watchlistStocks: watchlist,
  liveQuotes, liveSymbols, accountsError, execution, monitorStatus, monitorEnabled, onOpenAddAccount, onRefreshAccounts,
  onExecutionChanged, portfolioRequest }: AgentTeamPageProps & {
  active: boolean
  accounts: GuardianAccount[]
  accountId?: number
  onAccountChange: (id: number) => void
  today?: GuardianTodayResponse
  liveToday?: GuardianTodayResponse
  todayError?: string
  onTodayChanged: () => void | Promise<void>
  accountsError: string
  execution: ExecutionStatus | null
  monitorStatus?: MonitorStatus | null
  monitorEnabled?: boolean
  onOpenAddAccount: () => void
  onRefreshAccounts: () => Promise<void>
  onExecutionChanged: () => void | Promise<unknown>
  portfolioRequest?: PortfolioRequest
  onAccountsChanged: (selectedId?: number) => void | Promise<void>
  stockRequest?: QuickStock & { nonce: number }
  renderStockTools?: (symbol: string, accountId?: number, name?: string) => ReactNode
  watchlistStocks?: QuickStock[]
  liveQuotes: LiveQuotesResponse['quotes']
  liveSymbols: Set<string>
}) {
  const [opened, setOpened] = useState(active)
  const [roster, setRoster] = useState<TeamRosterResponse | null>(null)
  const [agentTeamsStatus, setAgentTeamsStatus] = useState<AgentTeamsStatus>()
  const [cloudConfigured, setCloudConfigured] = useState(() => isCloudMode && isCloudLlmConfigured())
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
  const wide = useMediaMatch(wideQuery)
  const [canvasLayout, setCanvasLayout] = useState<CanvasLayout>(readCanvasLayout)
  const [canvasMode, setCanvasMode] = useState<CanvasMode>('lookup')
  const [monitorTab, setMonitorTab] = useState<MonitorTab>('market')
  const [portfolioFocus, setPortfolioFocus] = useState<PortfolioRequest>()
  const [lookupState, setLookupState] = useState<IndependentLookup | null>(readSavedLookup)
  const [attachedStock, setAttachedStock] = useState<QuickStock & Pick<TeamChatOptions, 'focus_days' | 'focus_range'>>()
  const [unseenArtifact, setUnseenArtifact] = useState<TeamArtifact>()
  const [mobilePane, setMobilePane] = useState<'chat' | 'analysis'>('chat')
  const [analysisWidth, setAnalysisWidth] = useState(50)
  const [stockToolsOpen, setStockToolsOpen] = useState(false)
  const [quickRange, setQuickRange] = useState<PriceRange>()
  const [chartQuote, setChartQuote] = useState<LiveQuoteTick>()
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
  const liveTab = useRef<HTMLButtonElement>(null)
  const analysisScroll = useRef<HTMLDivElement>(null)
  const splitterOrigin = useRef<{ start: number; width: number; total: number }>()
  const handledStockRequest = useRef<number>()
  const handledPortfolioRequest = useRef<number>()

  const canSend = !sessionBusy && !streaming
  const canCompose = canSend && recoverySessionId === null && (!isCloudMode || cloudConfigured)
  const canStop = streaming && !!stream.current && !stream.current.signal.aborted
  const activeSession = room?.session
  const viewId = activeSession?.id ?? 0
  const lookupStock = lookupState?.stock
  const lookupPeriod = lookupState?.period ?? defaultChartPeriod()
  const todaySnapshot = liveToday ?? today
  const lookupHolding = todaySnapshot?.holdings.find(holding => holding.symbol === lookupStock?.symbol)
  const holdingBySymbol = new Map(todaySnapshot?.holdings.map(holding => [holding.symbol, holding]))
  const watchlistStocks = watchlist ?? []
  const research = (room?.artifacts ?? []).filter(isResearchArtifact)
  const latest = isCloudMode ? research[research.length - 1] : research.reduce<TeamArtifact | undefined>((previous, candidate) => !previous || artifactTurn(candidate) > artifactTurn(previous) || (artifactTurn(candidate) === artifactTurn(previous) && candidate.id > previous.id) ? candidate : previous, undefined)
  const pinnedId = activeSession ? views[activeSession.id]?.pin : undefined
  const analysisVisible = wide ? canvasLayout !== 'closed' : mobilePane === 'analysis'
  const canvasStateRef = useRef({ analysisVisible, canvasMode, pinnedId, manualArtifactId })
  canvasStateRef.current = { analysisVisible, canvasMode, pinnedId, manualArtifactId }
  const current = research.find(artifact => artifact.id === (manualArtifactId ?? pinnedId)) ?? latest
  const orderedResearch = isCloudMode ? research : [...research].sort((a, b) => a.id - b.id)
  const currentIndex = orderedResearch.findIndex(item => item.id === current?.id)
  const liveCanvasOpen = analysisVisible && canvasMode === 'live'
  const monitorOpen = analysisVisible && canvasMode === 'lookup' && !lookupStock
  const marketOpen = monitorOpen && monitorTab === 'market'
  const portfolioOpen = monitorOpen && monitorTab !== 'market'
  const analysisContent = canvasMode === 'lookup' ? lookupStock?.symbol ?? monitorTab : current?.id
  const todayEvents = useTodayEvents(today, onTodayChanged)
  const eventCount = todayEvents.events.length
  const eventBadge = eventCount > 0 && <span className="today-event-count font-num" aria-label={eventCount + ' 条待处理事项'}>{eventCount}</span>
  const activeScope = current ? artifactScope(current) : null
  const canOpenCurrent = activeScope === null || activeScope === selectedAccountId
  const artifactStock = canOpenCurrent ? stockInArtifact(current) : undefined
  const relatedStock = artifactStock ? [lookupStock, holdingBySymbol.get(artifactStock.symbol), ...watchlistStocks].find(stock => stock?.symbol === artifactStock.symbol && stock.name) ?? artifactStock : undefined
  const stockNote = current?.payload.kind === 'explanation' && canOpenCurrent ? artifactStock : undefined
  const preservedChart = stockNote && current ? research.reduce<TeamArtifact | undefined>((candidate, item) => {
    const payload = asRecord(item.payload.result ?? item.payload)
    return item.id < current.id && (!candidate || item.id > candidate.id) && artifactScope(item) === activeScope &&
      stockInArtifact(item)?.symbol === stockNote.symbol && Array.isArray(payload.bars) && payload.bars.length ? item : candidate
  }, undefined) : undefined
  const legacyArtifacts = (room?.artifacts ?? []).filter(artifact => !isResearchArtifact(artifact))
  const sessionMcpArtifacts = research.filter(artifact => artifact.payload.mcp_tool && artifactTurn(artifact) === 0 &&
    (artifactScope(artifact) === null || artifactScope(artifact) === selectedAccountId))
  const mentionMatch = mentionCaret === null ? null : mentionAtCaret.exec(draft.slice(0, mentionCaret))
  const mentions = isCloudMode ? [{ alias: '@投研经理', role: 'manager' }, ...agentTeamsMentions]
    : agentTeamsStatus?.primary_enabled || agentTeamsStatus?.connected ? [
    ...agentTeamsMentions,
    ...(agentTeamsStatus?.workers ?? []).filter(worker => !agentTeamsMentions.some(mention => mention.role === worker.name))
      .map(worker => ({ alias: `@${worker.name}`, role: worker.name })),
  ] : [...agentTeamsMentions, ...offlineMentions]
  const matchingMentions = mentionMatch ? mentions.filter(({ alias }) => alias.startsWith(mentionMatch[0])) : []
  const selectedMention = matchingMentions.length ? matchingMentions[mentionIndex % matchingMentions.length] : undefined
  const evidenceByMessage = new Map<number, TeamArtifact[]>()
  let turnId: number | undefined
  for (const message of room?.messages ?? []) {
    if (message.sender_role === 'user') turnId = message.id
    else if (isCloudMode || message.sender_role === 'manager') {
      const savedTurn = message.tool_calls.find(call => call.turn_id != null)?.turn_id ?? turnId
      evidenceByMessage.set(message.id, research.filter(artifact => artifactTurn(artifact) === savedTurn))
    }
  }

  if (actionsRef) actionsRef.current = {
    newSession: () => { showChat(); void newSession() },
    selectSession: (id) => { showChat(); void selectSession(id) },
    requestDeleteSession: (session) => { setError(''); setDeleteTarget(session) },
  }

  useEffect(() => {
    onSessionsChange?.({
      sessions,
      activeSessionId: activeSession?.id,
      activeTitle: activeSession ? humanizeStatusText(activeSession.title) : undefined,
      busy: !canSend,
    })
  }, [onSessionsChange, sessions, activeSession?.id, activeSession?.title, canSend])

  useEffect(() => {
    if (active) setOpened(true)
  }, [active])

  useEffect(() => {
    if (!isCloudMode) return
    const refresh = () => setCloudConfigured(isCloudLlmConfigured())
    refresh()
    window.addEventListener(cloudLlmUpdated, refresh)
    window.addEventListener('storage', refresh)
    window.addEventListener('focus', refresh)
    return () => {
      window.removeEventListener(cloudLlmUpdated, refresh)
      window.removeEventListener('storage', refresh)
      window.removeEventListener('focus', refresh)
    }
  }, [active])

  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    api.getTeamRoster(controller.signal).then(setRoster).catch(() => {})
    api.getAgentTeamsStatus(controller.signal).then(status => {
      if (!controller.signal.aborted) setAgentTeamsStatus(status)
    }).catch(() => {})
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
  }, [active, room?.messages, activity, streaming, wide, mobilePane, canvasLayout])

  useEffect(() => {
    if (activeSession?.id) roomPreference(activeSession.id)
  }, [activeSession?.id])

  useEffect(() => {
    if (analysisScroll.current) analysisScroll.current.scrollTop = 0
  }, [analysisContent, canvasMode])

  useEffect(() => {
    try { localStorage.setItem(canvasLayoutStorageKey, canvasLayout) }
    catch { /* Browser storage is optional. */ }
  }, [canvasLayout])

  useEffect(() => {
    try {
      if (lookupState) localStorage.setItem(lookupStorageKey, JSON.stringify(lookupState))
      else localStorage.removeItem(lookupStorageKey)
    } catch { /* Browser storage is optional. */ }
  }, [lookupState])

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

  function openCanvas(mode: CanvasMode) {
    setCanvasLayout(layout => layout === 'closed' ? 'split' : layout)
    setCanvasMode(mode)
    setMobilePane('analysis')
  }

  function openLookupStock(stock: QuickStock) {
    setPortfolioFocus(undefined)
    setLookupState(previous => previous?.stock.symbol === stock.symbol
      ? { ...previous, stock: { ...stock, name: stock.name || previous.stock.name } }
      : { stock, period: defaultChartPeriod(), line: false })
    if (stock.symbol !== lookupStock?.symbol) {
      setQuickRange(undefined)
      setChartQuote(undefined)
      setStockToolsOpen(false)
    }
    openCanvas('lookup')
  }

  function openMonitorTab(tab: MonitorTab) {
    setMonitorTab(tab)
    setPortfolioFocus(undefined)
    setLookupState(null)
    setStockToolsOpen(false)
    setQuickRange(undefined)
    setChartQuote(undefined)
    openCanvas('lookup')
  }

  useEffect(() => {
    if (!active || !stockRequest || handledStockRequest.current === stockRequest.nonce) return
    handledStockRequest.current = stockRequest.nonce
    openLookupStock({ symbol: stockRequest.symbol, name: stockRequest.name })
  }, [active, stockRequest])

  useEffect(() => {
    if (!active || !portfolioRequest || handledPortfolioRequest.current === portfolioRequest.nonce) return
    handledPortfolioRequest.current = portfolioRequest.nonce
    openMonitorTab(portfolioRequest.tab)
    setPortfolioFocus(portfolioRequest)
  }, [active, portfolioRequest])

  function enterRoom(next: TeamSessionDetail | null) {
    followMessages.current = true
    setRoom(next)
    setTasks([])
    setThought('')
    setDraft('')
    setChartContext(undefined)
    setAttachedStock(undefined)
    setManualArtifactId(undefined)
    setUnseenArtifact(undefined)
    setSelectedAccountId(undefined)
    setMentionCaret(null)
    setRecoverySessionId(null)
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
    const requestOptions: TeamChatOptions = {
      workspace: true,
      account_id: selectedAccountId,
      focus_symbol: attachedStock?.symbol,
      ...(attachedStock && !attachedContext ? { focus_days: attachedStock.focus_days, focus_range: attachedStock.focus_range } : {}),
      ...(!attachedStock && canOpenCurrent && current && current.id !== latest?.id ? { artifact_id: current.id } : {}),
      client_request_id: globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`,
      ...(attachedContext ? { artifact_id: attachedContext.artifactId, chart_context: attachedContext.context } : {}),
      ...options,
    }
    let id = activeSession?.id
    let completed = false
    let failure = ''
    const followedArtifacts = new Set<number>()
    const handleIncomingArtifact = (artifact: TeamArtifact) => {
      if (id === undefined || followedArtifacts.has(artifact.id) || !isResearchArtifact(artifact)) return
      followedArtifacts.add(artifact.id)
      const live = canvasStateRef.current
      if (live.pinnedId || (live.analysisVisible && live.canvasMode === 'lookup')) {
        setUnseenArtifact(artifact)
        return
      }
      if (!live.analysisVisible) {
        canvasStateRef.current = { ...live, analysisVisible: true, canvasMode: 'live', manualArtifactId: undefined }
        openCanvas('live')
      }
      if (live.manualArtifactId !== undefined) setManualArtifactId(undefined)
      setUnseenArtifact(undefined)
    }
    setStreaming(true)
    setError('')
    setMentionCaret(null)
    setTasks([])
    setThought('')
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
            handleIncomingArtifact(data as TeamArtifact)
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
            const newArtifact = isCloudMode
              ? saved.artifacts.filter(item => isResearchArtifact(item) && !room?.artifacts.some(existing => existing.id === item.id)).slice(-1)[0]
              : saved.artifacts.reduce<TeamArtifact | undefined>((latest, item) => isResearchArtifact(item) &&
                artifactTurn(item) > lastSavedMessageId && (!latest || item.id > latest.id) ? item : latest, undefined)
            if (newArtifact) handleIncomingArtifact(newArtifact)
            setRoom(saved)
            setSessions((items) => [saved.session, ...items.filter((session) => session.id !== saved.session.id)])
            if (!completed && !saved.messages.some((item) => item.sender_role === 'user' && item.content === message
              && (isCloudMode ? !room?.messages.some(previous => previous.id === item.id) : item.id > lastSavedMessageId))) {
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

  function showChat() {
    if (wide && canvasLayout === 'full') setCanvasLayout('split')
    setMobilePane('chat')
  }

  function focusComposer() {
    showChat()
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

  function revealEvidence(artifact: TeamArtifact) {
    openCanvas('live')
    setManualArtifactId(artifact.id)
    setUnseenArtifact(undefined)
    requestAnimationFrame(() => liveTab.current?.focus({ preventScroll: true }))
  }

  function attachStockToChat(stock: QuickStock, prompt?: string) {
    const fromLookup = canvasMode === 'lookup' && stock.symbol === lookupStock?.symbol
    setAttachedStock({
      ...stock,
      focus_days: fromLookup && typeof lookupPeriod === 'number' ? lookupPeriod : undefined,
      focus_range: fromLookup ? quickRange : undefined,
    })
    if (prompt) editPrompt(prompt)
    else {
      setChartContext(undefined)
      focusComposer()
    }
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
    const scope = artifactScope(artifact)
    const symbol = stockInArtifact(artifact)?.symbol
    const holding = scope === null || scope === today?.account?.id ? today?.holdings.find(row => row.symbol === symbol) : undefined
    return <Fragment key={artifact.id}>
      {artifact.payload.mcp_tool === 'draft_action' && <ResearchAction artifact={artifact} onConfirm={confirmAction} onNavigate={onNavigate} />}
      <ResearchEvidence artifact={artifact} selection={views[viewId]?.selections?.[artifact.id]} options={views[viewId]?.options?.[artifact.id]}
        onSelection={selection => setArtifactSelection(artifact.id, selection)} onOptions={options => setArtifactOptions(artifact.id, options)}
        onAsk={(context, symbol) => askFromChart(artifact, context, symbol)} busy={!canCompose} holding={holding}
        onRun={spec => { void send('按更新后的规则检验结果。', { artifact_id: artifact.id, run_spec: spec, chart_context: undefined }) }} />
    </Fragment>
  }

  async function confirmAction(artifact: TeamArtifact, values: ResearchRow) {
    const scope = artifactScope(artifact)
    if (scope !== null && scope !== selectedAccountId) throw new Error('请选择草稿对应的账本。')
    const receipt = await api.confirmResearchAction(artifact.session_id, artifact.id, values)
    setRoom(previous => previous?.session.id === artifact.session_id ? {
      ...previous, artifacts: previous.artifacts.map(item => item.id === artifact.id ? { ...item, payload: { ...item.payload, receipt } } : item),
    } : previous)
    if (receipt.rule_id) void onExecutionChanged()
    if (receipt.holding_id) await onAccountsChanged()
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

  const artifactNotice = unseenArtifact && <div className="research-follow-notice">
    <span role="status">对话生成了新视图：{artifactScope(unseenArtifact) === null || artifactScope(unseenArtifact) === selectedAccountId
      ? humanizeStatusText(unseenArtifact.title) : '请选择对应账本'}</span>
    <button type="button" className="research-secondary" onClick={() => revealEvidence(unseenArtifact)}>立即查看<ArrowUpRight size={14} /></button>
    <button type="button" className="research-icon" aria-label="忽略提示" onClick={() => setUnseenArtifact(undefined)}><X size={15} /></button>
  </div>

  return (
    <section aria-label="投研对话" className="research-shell"
      style={{ '--analysis-share': `${analysisWidth}%` } as CSSProperties}>
      {active && selectedArtifact && <TeamArtifactDialog {...selectedArtifact} watchlistSymbols={watchlistSymbols}
        onOpenStock={onOpenStock} onNavigate={onNavigate} onChanged={onChanged} onClose={() => setSelectedArtifact(null)} />}
      {deleteTarget && createPortal(
        <WorkbenchDialog title="删除投研会话" busy={sessionBusy} error={error} onClose={() => { setDeleteTarget(null); setError('') }}>
          <p className="break-words text-sm text-zinc-700">删除「{deleteTarget.title}」及其对话记录？</p>
          <div className="mt-4 flex flex-wrap justify-end gap-2">
            <button type="button" className={secondaryButton} disabled={sessionBusy} onClick={() => { setDeleteTarget(null); setError('') }}>取消</button>
            <button type="button" className={`${secondaryButton} border-red-200 text-red-700 hover:bg-red-50`} disabled={sessionBusy} onClick={() => void removeSession(deleteTarget)}>删除会话</button>
          </div>
        </WorkbenchDialog>, document.body
      )}

      <div className="research-workarea" data-canvas-layout={canvasLayout}>
        {!wide && <nav aria-label="投研工作区" className="research-mobile-tabs">
          <button type="button" aria-pressed={mobilePane === 'chat'} onClick={() => setMobilePane('chat')}>对话</button>
          <button ref={liveTab} type="button" aria-pressed={liveCanvasOpen}
            onClick={() => unseenArtifact ? revealEvidence(unseenArtifact) : openCanvas('live')}>
            画布
            {unseenArtifact && <span className="research-live-dot" aria-label="有新视图" />}
          </button>
          <button type="button" aria-pressed={marketOpen} onClick={() => openMonitorTab('market')}>大盘</button>
          <button type="button" aria-pressed={portfolioOpen} onClick={() => openMonitorTab('holdings')}>
            持仓{eventBadge}
          </button>
        </nav>}
        <section aria-label="投资助手对话" className="research-chat" hidden={wide ? canvasLayout === 'full' : mobilePane !== 'chat'}>
          {!analysisVisible && artifactNotice}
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
                <h1>{attachedStock ? `聊聊${attachedStock.name || attachedStock.symbol}` : '今天想研究什么？'}</h1>
                <div className="research-starters" aria-label="可编辑的提问示例">
                  {(attachedStock ? [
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
          {streaming && <div role="status" className="research-activity"><span className="research-local-dot" /><span>{humanizeStatusText(activity)}</span></div>}
            {(error || recoverySessionId !== null) && !deleteTarget && <div className="research-chat-error">
              {error && <p role="alert">{error}</p>}
              {recoverySessionId !== null && <button type="button" className={secondaryButton} disabled={sessionBusy} onClick={() => void selectSession(recoverySessionId)}>重新读取会话</button>}
            </div>}
            {isCloudMode && !cloudConfigured && <div className="research-offline-banner">
              <CircleAlert size={15} aria-hidden="true" />
              <span>尚未配置你的大模型 API Key（仅保存在当前浏览器本地），配置后即可开启多智能体投研对话</span>
              <button type="button" onClick={() => onNavigate({ tab: 'settings' })}>去配置模型<ArrowUpRight size={14} aria-hidden="true" /></button>
            </div>}
            {!isCloudMode && agentTeamsStatus !== undefined && !agentTeamsStatus.connected && <div className="research-offline-banner">
              <CircleAlert size={15} aria-hidden="true" />
              <span>AgentTeams 投研服务暂未连接，请前往系统设置检查服务状态</span>
              <button type="button" onClick={() => onNavigate({ tab: 'settings' })}>系统设置<ArrowUpRight size={14} /></button>
            </div>}
            <form onSubmit={event => { event.preventDefault(); void send(draft) }} className="research-composer">
              <label htmlFor="team-composer" className="sr-only">问投资助手</label>
              {attachedStock && <div className="research-attachment"><CandlestickChart size={14} />
                <span>正在追问 {[attachedStock.name, attachedStock.symbol].filter(Boolean).join(' · ')}</span>
                <button type="button" className="research-icon" aria-label="移除股票引用" onClick={() => setAttachedStock(undefined)}><X size={13} /></button>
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
                  placeholder={attachedStock ? `问问${attachedStock.name || attachedStock.symbol}…` : '问投资助手…'} onChange={event => {
                    setDraft(event.target.value)
                    setMentionCaret(event.target.selectionStart)
                    setMentionIndex(0)
                  }} onSelect={event => setMentionCaret(event.currentTarget.selectionStart)} onBlur={() => setMentionCaret(null)} onKeyDown={handleComposerKey} />
                {streaming ? <button type="button" className="research-send research-stop" aria-label="停止" disabled={!canStop}
                  onClick={() => { stream.current?.abort(); setActivity('正在停止协作') }}><Square size={15} /></button>
                  : <button type="submit" className="research-send" aria-label="发送" disabled={!draft.trim() || !canCompose}><ArrowUp size={21} strokeWidth={2} /></button>}
              </div>
              <div className="research-composer-tools">
                {accounts.length > 0 && <label className="research-account" title={isCloudMode ? '关联后，本轮对话可使用此账本的持仓与日志。' : undefined}><Briefcase size={15} />
                  <span className="research-account-wrap">
                    <select aria-label="选择用于本会话的账本" value={selectedAccountId ?? ''} onChange={event => {
                      setSelectedAccountId(Number(event.target.value) || undefined)
                      if (chartContext && room?.artifacts.some(artifact => artifact.id === chartContext.artifactId && artifactScope(artifact) !== null)) setChartContext(undefined)
                    }}>
                      <option value="">关联账本</option>{accounts.map(account => <option key={account.id} value={account.id}>{account.name}</option>)}
                    </select>
                  </span>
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
        </section>

        {wide && canvasLayout === 'split' && <div role="separator" className="research-splitter" tabIndex={0} aria-label="调整分析区宽度" aria-orientation="vertical"
          aria-valuemin={34} aria-valuemax={66} aria-valuenow={analysisWidth} onKeyDown={event => {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
            event.preventDefault()
            setAnalysisWidth(width => event.key === 'Home' ? 34 : event.key === 'End' ? 66 : Math.max(34, Math.min(66, width + (event.key === 'ArrowLeft' ? 3 : -3))))
          }} onPointerDown={event => {
            splitterOrigin.current = { start: event.clientX, width: analysisWidth, total: event.currentTarget.parentElement?.clientWidth ?? 1 }
            event.currentTarget.setPointerCapture(event.pointerId)
          }} onPointerMove={event => {
            const origin = splitterOrigin.current
            if (origin) setAnalysisWidth(Math.round(Math.max(34, Math.min(66, origin.width + (origin.start - event.clientX) / origin.total * 100))))
          }} onPointerUp={() => { splitterOrigin.current = undefined }} onLostPointerCapture={() => { splitterOrigin.current = undefined }} />}

        <aside aria-label="投研画布" className="research-analysis" hidden={!analysisVisible}>
          <header className="research-analysis-top">
            {canvasMode === 'live' ?
              <h2 className="research-analysis-title"><ChartNoAxesCombined size={16} aria-hidden="true" />实时画布</h2> :
              <h2 className="research-analysis-title">
                {lookupStock ? <CandlestickChart size={16} aria-hidden="true" /> : monitorTab === 'market' ? <TrendingUp size={16} aria-hidden="true" />
                  : monitorTab === 'holdings' ? <Briefcase size={16} aria-hidden="true" /> : <Bell size={16} aria-hidden="true" />}
                {lookupStock ? '个股快查' : monitorTitles[monitorTab]}
                {!lookupStock && monitorTab === 'alerts' && eventBadge}
              </h2>}
            <div className="research-canvas-controls">
              {wide && (canvasLayout === 'full' ?
                <button type="button" className="research-secondary research-restore-split" onClick={() => setCanvasLayout('split')}><Minimize2 size={15} />返回分屏</button> :
                <button type="button" className="research-icon" title="全宽查看" aria-label="全宽查看" onClick={() => setCanvasLayout('full')}><Maximize2 size={16} /></button>)}
              <button type="button" className={wide && canvasLayout === 'full' ? 'research-secondary' : 'research-icon'} title="收起画布" aria-label="收起画布"
                onClick={() => wide ? setCanvasLayout('closed') : setMobilePane('chat')}><X size={16} />{wide && canvasLayout === 'full' && '收起画布'}</button>
            </div>
          </header>
          {analysisVisible && artifactNotice}
          {canvasMode === 'lookup' &&
            <div className="research-lookup-bar">
              <StockQuickLookup onSelect={openLookupStock} />
              <div className="monitor-subtabs" role="tablist" aria-label="查股与盯盘">
                {monitorTabs.map((id, index) => (
                  <button key={id} id={'monitor-tab-' + id} type="button" role="tab" aria-selected={!lookupStock && monitorTab === id}
                    aria-controls="monitor-tab-pane" tabIndex={monitorTab === id ? 0 : -1} onClick={() => openMonitorTab(id)}
                    onKeyDown={event => {
                      const last = monitorTabs.length - 1
                      const next = event.key === 'ArrowRight' ? (index + 1) % monitorTabs.length
                        : event.key === 'ArrowLeft' ? (index + last) % monitorTabs.length
                          : event.key === 'Home' ? 0 : event.key === 'End' ? last : undefined
                      if (next == null) return
                      event.preventDefault()
                      const tab = monitorTabs[next]
                      openMonitorTab(tab)
                      document.getElementById('monitor-tab-' + tab)?.focus()
                    }}>
                    {monitorTitles[id]}{id === 'alerts' && eventBadge}
                  </button>
                ))}
              </div>
            </div>}
          <div ref={analysisScroll} className="research-analysis-scroll">
            {canvasMode === 'live' ? <>
              {current && <div className="research-live-toolbar">
                {orderedResearch.length > 1 && <div className="research-artifact-pager">
                  <button type="button" className="research-icon" aria-label="上一张视图" disabled={currentIndex <= 0}
                    onClick={() => setManualArtifactId(orderedResearch[currentIndex - 1].id)}><ChevronLeft size={16} /></button>
                  <span className="research-artifact-counter font-num">{currentIndex + 1} / {orderedResearch.length}</span>
                  <button type="button" className="research-icon" aria-label="下一张视图" disabled={currentIndex < 0 || currentIndex >= orderedResearch.length - 1}
                    onClick={() => setManualArtifactId(orderedResearch[currentIndex + 1].id)}><ChevronRight size={16} /></button>
                </div>}
                <div className="research-live-actions">
                  {relatedStock && <button type="button" className="research-board-link" onClick={() => openLookupStock(relatedStock)}>查看 {relatedStock.name || relatedStock.symbol} 行情<ArrowUpRight size={14} /></button>}
                  {canOpenCurrent && <button type="button" className="research-secondary research-pin-btn" aria-pressed={pinnedId === current.id} onClick={togglePin}>
                    {pinnedId === current.id ? <><PinOff size={14} />已固定</> : <><Pin size={14} />固定视图</>}
                  </button>}
                </div>
              </div>}
              {current && canOpenCurrent ? <>
                {preservedChart && renderEvidence(preservedChart)}
                {renderEvidence(current)}
              </> : current ?
                  <section className="research-scope"><ShieldCheck size={25} /><h2>请选择对应账本</h2><p>这份资料需要使用生成它的账本。</p>
                    <button type="button" className="research-primary" onClick={() => focusComposer()}>回到对话</button>
                  </section> : <section className="research-live-empty">
                    <ChartNoAxesCombined size={26} aria-hidden="true" />
                    <h2>等待对话生成图表与表格</h2>
                    <p>在左侧提问 K 线、分时、股票对比、均价统计表或策略回测时，可视化结果会自动呈现在这里。</p>
                    <button type="button" className="research-board-link" onClick={() => openMonitorTab('market')}>查看 A 股大盘<ArrowUpRight size={14} /></button>
                  </section>}
              {sessionMcpArtifacts.length > 0 && <details className="research-legacy"><summary><FolderOpen size={16} />会话研究资料</summary>
                {[...sessionMcpArtifacts].reverse().map(artifact => <button type="button" className="research-legacy-artifact" key={artifact.id}
                  onClick={() => revealEvidence(artifact)}>{artifact.title}<ArrowUpRight size={14} /></button>)}
              </details>}
              {Boolean(tasks.length || thought || legacyArtifacts.length) && <details className="research-legacy"><summary><ClipboardList size={16} />任务与历史产物</summary>
                {thought && <p>{humanizeStatusText(thought)}</p>}
                {tasks.map(task => {
                  const { icon: Icon, color, label } = taskStates[task.status]
                  return <div className="research-legacy-task" key={task.id}><Icon size={15} className={color} /><span><strong>{humanizeStatusText(roster?.roster[task.agent]?.name || agentMeta(task.agent).name)} · {label}</strong><small>{humanizeStatusText(task.summary || task.instruction)}</small></span></div>
                })}
                {legacyArtifacts.map(artifact => {
                  const type = artifactTypes[artifact.artifact_type]
                  const Icon = type?.icon || FolderOpen
                  return <button type="button" className="research-legacy-artifact" key={artifact.id} disabled={!type} onClick={() => openArtifact(artifact)}><Icon size={16} />{artifact.title}<ArrowUpRight size={14} /></button>
                })}
              </details>}
            </> : <>
              {lookupStock ? <div className="research-quick-stock">
                <div className="research-lookup-stock-bar">
                  <button type="button" className="research-board-link" onClick={() => openMonitorTab(monitorTab)}><ChevronLeft size={15} />返回</button>
                  <button type="button" className="research-primary" disabled={!canCompose} onClick={() => attachStockToChat(lookupStock)}>带入对话追问<ArrowUpRight size={14} /></button>
                </div>
                <StockQuickProfile key={lookupStock.symbol} stock={lookupStock} liveQuote={chartQuote} />
                <QuickPriceChart key={`chart-${lookupStock.symbol}`} symbol={lookupStock.symbol} period={lookupPeriod} line={Boolean(lookupState?.line)} holding={lookupHolding}
                  height={wide && canvasLayout === 'full' ? 340 : 240} enabled={active && analysisVisible} batched={liveSymbols.has(lookupStock.symbol)} liveTick={liveQuotes[lookupStock.symbol]} onLiveQuote={setChartQuote}
                  onLine={line => setLookupState(previous => previous && { ...previous, line })}
                  onPeriod={period => {
                    setQuickRange(undefined)
                    setLookupState(previous => previous && { ...previous, period })
                  }} onRange={setQuickRange} onAsk={prompt => attachStockToChat(lookupStock, prompt)} busy={!canCompose} />
                {lookupHolding && <TodayHoldingRisk holding={lookupHolding} />}
                {renderStockTools && <section className="quick-stock-tools">
                  <button type="button" className="research-board-tools" aria-expanded={stockToolsOpen} onClick={() => setStockToolsOpen(!stockToolsOpen)}><Wrench size={16} />深度研究与工具<ChevronDown size={15} /></button>
                  {stockToolsOpen && renderStockTools(lookupStock.symbol, accountId, lookupStock.name)}
                </section>}
              </div> : <div className="monitor-tab-pane" id="monitor-tab-pane" role="tabpanel" aria-labelledby={'monitor-tab-' + monitorTab}>
                {monitorTab === 'market' ? <MarketOverviewCard enabled={active && marketOpen} busy={!canCompose} onAskMarket={prompt => {
                  setAttachedStock(undefined)
                  editPrompt(prompt)
                }} /> : <Suspense fallback={<p role="status" className="text-sm text-zinc-600">正在读取持仓与提醒…</p>}>
                  <MyStocksPanel key={accountId ?? 'default'} view={monitorTab} isFullWidth={wide && canvasLayout === 'full'}
                    enabled={active && analysisVisible} accounts={accounts} accountId={accountId} accountsError={accountsError}
                    today={today} liveToday={liveToday} todayError={todayError} todayEvents={todayEvents} execution={execution}
                    watchlist={watchlist} liveQuotes={liveQuotes} liveSymbols={liveSymbols} focusRequest={portfolioFocus}
                    monitorStatus={monitorStatus} monitorEnabled={monitorEnabled} canCompose={canCompose}
                    onAccountChange={onAccountChange} onOpenAddAccount={onOpenAddAccount} onNavigate={onNavigate}
                    onRefreshAccounts={onRefreshAccounts} onTodayChanged={onTodayChanged} onExecutionChanged={onExecutionChanged}
                    onWatchlistChanged={onChanged} onAskStock={attachStockToChat} onSwitchView={openMonitorTab} />
                </Suspense>}
              </div>}
            </>}
          </div>
        </aside>
        {wide && <aside aria-label="右侧工具栏" className="research-right-rail">
          <div role="group" aria-label="画布与盯盘入口">
            <button ref={liveTab} type="button" className="research-rail-btn" title="画布"
              aria-pressed={liveCanvasOpen} onClick={() => {
                if (liveCanvasOpen) setCanvasLayout('closed')
                else if (unseenArtifact) revealEvidence(unseenArtifact)
                else openCanvas('live')
              }}>
              <ChartNoAxesCombined size={18} strokeWidth={1.7} aria-hidden="true" /><span>画布</span>
              {unseenArtifact && <span className="research-rail-dot" aria-label="有新视图" />}
            </button>
            <button type="button" className="research-rail-btn" title="大盘" aria-pressed={marketOpen}
              onClick={() => marketOpen ? setCanvasLayout('closed') : openMonitorTab('market')}>
              <TrendingUp size={18} strokeWidth={1.7} aria-hidden="true" /><span>大盘</span>
            </button>
            <button type="button" className="research-rail-btn" title="持仓" aria-pressed={portfolioOpen}
              onClick={() => portfolioOpen ? setCanvasLayout('closed') : openMonitorTab('holdings')}>
              <Briefcase size={18} strokeWidth={1.7} aria-hidden="true" /><span>持仓</span>
              {eventCount > 0 && <span className="research-rail-badge font-num" aria-label={eventCount + ' 条待处理事项'}>{eventCount}</span>}
            </button>
          </div>
        </aside>}
      </div>
    </section>
  )
}
