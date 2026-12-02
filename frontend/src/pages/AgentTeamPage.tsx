import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import {
  ArrowUp, ArrowUpRight, AtSign, Bell, Briefcase, CheckCircle2, ChevronDown, Circle, CircleAlert,
  ClipboardList, Filter, FlaskConical, FolderOpen, LineChart, ListTree, MessageSquare,
  PanelLeft, PanelRight, Plus, Radar, ShieldCheck, Square, Trash2, Users, Wrench,
} from 'lucide-react'
import {
  api, type TeamArtifact, type TeamCard, type TeamMessage, type TeamPlanEvent, type TeamRosterResponse,
  type TeamSession, type TeamSessionDetail,
} from '../api/client'
import { MarkdownView } from '../components/MarkdownView'
import { TeamArtifactDialog, TeamCards } from '../components/TeamCards'
import { WorkbenchDialog } from '../components/WorkbenchDialog'
import { secondaryButton } from '../components/workbenchStyles'
import type { RouteNavigate } from '../navigation'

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
}

const starters = [
  { icon: LineChart, prompt: '检查 600206 有研新材的行情与技术风险，并标明数据覆盖缺口' },
  { icon: FlaskConical, prompt: '用双均线策略回测 600206 有研新材近 120 个交易日的最大回撤' },
  { icon: ListTree, prompt: '复盘一下我的自选股当前强弱和风险' },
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

const iconButton = 'flex size-10 shrink-0 cursor-pointer items-center justify-center rounded-lg text-zinc-600 transition-colors hover:bg-slate-100 hover:text-[#1D4ED8] focus-visible:outline-2 focus-visible:outline-[#1D4ED8]'
const primaryButton = 'inline-flex min-h-10 cursor-pointer items-center justify-center gap-2 rounded-lg bg-[#1D4ED8] px-3 text-sm font-semibold text-white transition-colors hover:bg-[#1E40AF] enabled:active:-translate-y-px focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default disabled:opacity-50'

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

const mentionAtCaret = /@([^\s@，。！？、,.!?]*)$/

function ChatMessage({ message, ...actions }: {
  message: TeamMessage
  onInspect: (card: TeamCard) => void
} & AgentTeamPageProps) {
  const user = message.sender_role === 'user'
  const { icon: Icon, color } = agentMeta(message.sender_role)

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
          {message.tool_calls.length > 0 && (
            <div className="space-y-1.5">
              {message.tool_calls.map((call, index) => (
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
        </div>
      </div>
    </article>
  )
}

export function AgentTeamPage({ active, watchlistSymbols, onOpenStock, onNavigate, onChanged, accountScopedStockView }: AgentTeamPageProps & {
  active: boolean
  accountScopedStockView: boolean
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
  const [leftOpen, setLeftOpen] = useResponsivePane('(min-width: 1024px)')
  const [showRightPane, setShowRightPane] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<TeamSession | null>(null)
  const [selectedArtifact, setSelectedArtifact] = useState<{ card: TeamCard; createdAt?: string } | null>(null)
  const [recoverySessionId, setRecoverySessionId] = useState<number | null>(null)
  const operation = useRef<AbortController | null>(null)
  const stream = useRef<AbortController | null>(null)
  const nextLocalMessageId = useRef(-1)
  const messagesRef = useRef<HTMLDivElement>(null)
  const followMessages = useRef(true)
  const composer = useRef<HTMLTextAreaElement>(null)

  const canSend = !sessionBusy && !streaming
  const canCompose = canSend && recoverySessionId === null
  const canStop = streaming && !!stream.current && !stream.current.signal.aborted
  const activeSession = room?.session
  const workspaceCount = tasks.length + (room?.artifacts.length ?? 0)
  const mentionMatch = mentionCaret === null ? null : mentionAtCaret.exec(draft.slice(0, mentionCaret))
  const matchingMentions = mentionMatch ? mentions.filter(({ alias }) => alias.startsWith(mentionMatch[0])) : []
  const selectedMention = matchingMentions.length ? matchingMentions[mentionIndex % matchingMentions.length] : undefined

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
        const saved = await api.getTeamSession(items[0].id, signal)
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
    if (active && pane && followMessages.current) pane.scrollTop = pane.scrollHeight
  }, [active, room?.messages, activity, streaming])

  function enterRoom(next: TeamSessionDetail | null) {
    followMessages.current = true
    setRoom(next)
    setTasks([])
    setThought('')
    setDraft('')
    setMentionCaret(null)
    setRecoverySessionId(null)
    if (!window.matchMedia('(min-width: 1024px)').matches) setLeftOpen(false)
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
      setDeleteTarget(null)
      const remaining = sessions.filter(({ id }) => id !== session.id)
      setSessions(remaining)
      if (session.id !== activeSession?.id) return
      enterRoom(null)
      if (remaining.length) enterRoom(await api.getTeamSession(remaining[0].id, signal))
    })
  }

  async function send(text: string) {
    const message = text.trim()
    if (!message || !canCompose || operation.current) return
    const controller = new AbortController()
    const streamController = new AbortController()
    operation.current = controller
    stream.current = streamController
    const { signal } = controller
    const lastSavedMessageId = room?.messages.reduce((last, item) => Math.max(last, item.id), 0) ?? 0
    let id = activeSession?.id
    let completed = false
    let failure = ''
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
        setSessions((items) => [session, ...items])
      }
      followMessages.current = true
      setRoom({ ...current, messages: [...current.messages, {
        id: nextLocalMessageId.current--, session_id: current.session.id, sender_role: 'user', sender_name: '用户',
        content: message, tool_calls: [], cards: [], created_at: new Date().toISOString(),
      }] })
      setDraft('')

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
            setRoom((previous) => previous && { ...previous, artifacts: [...previous.artifacts, data as TeamArtifact] })
            break
          case 'message':
            setRoom((previous) => previous && { ...previous, messages: [...previous.messages, data as TeamMessage] })
            setActivity('投研经理正在整理结论')
            break
          case 'done':
            completed = true
            break
        }
      }, streamController.signal)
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
            setRoom(saved)
            setSessions((items) => [saved.session, ...items.filter((session) => session.id !== saved.session.id)])
            if (!completed && !saved.messages.some((item) => item.id > lastSavedMessageId && item.sender_role === 'user' && item.content === message)) {
              setDraft(message)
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
    <section aria-label="AI 投研团队" className="relative isolate flex h-[calc(100dvh-9rem)] min-h-[30rem] min-w-0 rounded-xl border border-zinc-200 bg-[#F8FAFC] shadow-[0_1px_2px_rgba(15,23,42,0.04)] md:h-[calc(100dvh-10rem)]">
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
      {leftOpen && (
        <>
          <button type="button" aria-label="关闭会话侧栏" onClick={() => setLeftOpen(false)} className="absolute inset-0 z-10 bg-slate-900/15 lg:hidden" />
          <aside id="team-sessions" aria-label="投研会话与成员" className="absolute inset-y-0 left-0 z-20 flex w-56 max-w-[85%] shrink-0 flex-col rounded-l-xl border-r border-zinc-200 bg-white lg:static lg:w-44 2xl:w-56">
            <div className="flex items-center gap-1 border-b border-zinc-200 p-3">
              <button type="button" className={`${primaryButton} flex-1`} disabled={!canSend} onClick={() => void newSession()}>
                <Plus size={16} strokeWidth={1.5} aria-hidden="true" /> 新建投研会话
              </button>
              <button type="button" className={`${iconButton} lg:hidden`} aria-label="关闭会话侧栏" onClick={() => setLeftOpen(false)}><PanelLeft size={17} strokeWidth={1.5} /></button>
            </div>
            <div className="flex min-h-0 flex-1 flex-col px-2 py-3">
              <h2 className="mx-2 mb-2 text-xs font-semibold text-zinc-600">会话历史</h2>
              <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto">
                {sessions.map((session) => {
                  const selected = session.id === activeSession?.id
                  return (
                    <li key={session.id} className={`group flex items-center gap-0.5 rounded-lg pr-0.5 ${selected ? 'bg-[#EFF6FF] text-[#1D4ED8]' : 'text-zinc-700 hover:bg-slate-50'}`}>
                      <button type="button" aria-current={selected ? 'true' : undefined} className="flex min-h-10 min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-lg pl-2 text-left text-xs font-medium focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default" disabled={!canSend} onClick={() => void selectSession(session.id)}>
                        <MessageSquare size={14} strokeWidth={1.5} className="shrink-0" aria-hidden="true" />
                        <span className="truncate" title={session.title}>{session.title}</span>
                      </button>
                      <button type="button" aria-label={`删除会话 ${session.title}`} className="mr-0.5 flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-md text-zinc-500 hover:bg-red-50 hover:text-red-700 focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:opacity-30 lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100" onClick={() => { setError(''); setDeleteTarget(session) }} disabled={!canSend}>
                        <Trash2 size={14} strokeWidth={1.5} aria-hidden="true" />
                      </button>
                    </li>
                  )
                })}
                {!sessions.length && <li className="px-2 text-xs text-zinc-500">{sessionBusy ? '正在加载会话' : '暂无会话'}</li>}
              </ul>
            </div>
            <div className="max-h-[55%] shrink-0 overflow-y-auto border-t border-zinc-200 p-3">
              <h2 className="flex items-center gap-2 text-xs font-semibold text-zinc-800"><Users size={15} strokeWidth={1.5} aria-hidden="true" /> AI 投研团队花名册</h2>
              {roster ? (
                <>
                  <ul className="mt-2 space-y-1">
                    {Object.entries(roster.roster).map(([role, member]) => {
                      const { icon: Icon, color } = agentMeta(role)
                      const model = member.tier === 'reasoning' ? roster.llm_reasoning_model : roster.llm_fast_model
                      const alias = role !== 'manager' ? member.aliases[0] : undefined
                      const itemClass = 'flex min-h-10 w-full items-center gap-2 rounded-lg px-1 text-left'
                      const label = (
                        <>
                          <span className={`flex size-8 shrink-0 items-center justify-center rounded-lg ${color}`}><Icon size={16} strokeWidth={1.5} aria-hidden="true" /></span>
                          <span className="min-w-0">
                            <span className="block truncate text-xs font-semibold text-zinc-800">{member.name}</span>
                            <span className="font-num block truncate text-xs text-zinc-500" title={model}>{model || '未指定模型'}</span>
                          </span>
                        </>
                      )
                      return (
                        <li key={role}>
                          {alias ? (
                            <button type="button" disabled={!canCompose} title={`插入 ${alias}`} className={`${itemClass} enabled:cursor-pointer enabled:hover:bg-[#EFF6FF] focus-visible:outline-2 focus-visible:outline-[#1D4ED8]`} onClick={() => {
                              if (!window.matchMedia('(min-width: 1024px)').matches) setLeftOpen(false)
                              insertMention(alias)
                            }}>
                              {label}
                            </button>
                          ) : <div className={itemClass}>{label}</div>}
                        </li>
                      )
                    })}
                  </ul>
                  {!roster.llm_configured && <p className="mt-3 rounded-md bg-amber-50 px-2 py-1 text-xs text-amber-800">当前使用规则模式</p>}
                </>
              ) : <p className="mt-2 text-xs text-zinc-500">{rosterError || '正在加载成员'}</p>}
            </div>
          </aside>
        </>
      )}

      <div className="flex min-w-0 flex-1 flex-col rounded-xl bg-white">
        <header className="flex min-h-14 shrink-0 items-center gap-2 border-b border-zinc-200 px-2 sm:px-3">
          <button type="button" className={iconButton} aria-label="切换会话侧栏" aria-expanded={leftOpen} aria-controls={leftOpen ? 'team-sessions' : undefined} onClick={() => setLeftOpen(!leftOpen)}>
            <PanelLeft size={18} strokeWidth={1.5} aria-hidden="true" />
          </button>
          <div className="min-w-0 flex-1">
            <h1 className="truncate text-sm font-semibold tracking-tight text-zinc-900" title={activeSession?.title}>{activeSession?.title || 'AI 投研团队'}</h1>
          </div>
          {streaming && <span className="flex shrink-0 items-center gap-1.5 text-xs font-medium text-[#1D4ED8]"><span className="size-1.5 rounded-full bg-[#1D4ED8] motion-safe:animate-pulse" />协作中</span>}
          <button type="button" className="flex min-h-10 shrink-0 cursor-pointer items-center gap-1.5 rounded-lg px-2 text-xs font-semibold text-zinc-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-[#1D4ED8]" aria-expanded={showRightPane} aria-controls={showRightPane ? 'team-workspace' : undefined} onClick={() => setShowRightPane((open) => !open)}>
            <PanelRight size={16} strokeWidth={1.5} aria-hidden="true" /> 任务与产物
            <span className={workspaceCount ? 'font-num rounded-md bg-blue-50 px-1.5 py-0.5 text-[#1D4ED8]' : 'font-num text-zinc-500'}>({workspaceCount})</span>
          </button>
        </header>

        <div ref={messagesRef} onScroll={(event) => {
          const pane = event.currentTarget
          followMessages.current = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 80
        }} className="min-h-0 flex-1 overflow-y-auto overscroll-contain bg-[#F8FAFC]">
          {room?.messages.length ? (
            <div className="mx-auto max-w-[58rem] space-y-5 p-3" aria-live="polite">
              {room.messages.map((message) => <ChatMessage key={message.id} message={message} watchlistSymbols={watchlistSymbols} onOpenStock={onOpenStock} onNavigate={onNavigate} onChanged={onChanged}
                onInspect={(card) => setSelectedArtifact({ card })} />)}
            </div>
          ) : sessionBusy ? (
            <div role="status" className="mx-auto max-w-[58rem] space-y-3 p-3" aria-label="正在加载会话">
              <div className="h-6 w-36 rounded-md bg-slate-200 motion-safe:animate-pulse" />
              <div className="h-28 rounded-xl border border-zinc-200 bg-white" />
            </div>
          ) : (
            <div className="mx-auto flex min-h-full max-w-2xl items-center p-3 sm:p-5">
              <div className="w-full rounded-xl border border-zinc-200 bg-white p-4 shadow-[0_1px_2px_rgba(15,23,42,0.04)] sm:p-6">
                <span className="flex size-10 items-center justify-center rounded-lg bg-[#EFF6FF] text-[#1D4ED8]"><Users size={22} strokeWidth={1.5} aria-hidden="true" /></span>
                <h2 className="mt-3 text-lg font-semibold tracking-tight text-zinc-900">开启一项投研任务</h2>
                <p className="mt-1 text-sm leading-relaxed text-zinc-600">发起一项研究，或用 @ 指定成员。</p>
                <div className="mt-4 grid gap-2">
                  {starters.map(({ icon: Icon, prompt }) => (
                    <button key={prompt} type="button" disabled={!canCompose} onClick={() => void send(prompt)} className="flex min-h-10 cursor-pointer items-center gap-2 rounded-lg border border-zinc-200 bg-white px-2.5 py-2 text-left text-xs leading-relaxed text-zinc-700 transition-colors hover:border-[#1D4ED8] hover:bg-[#EFF6FF] focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default disabled:opacity-50">
                      <Icon size={16} strokeWidth={1.5} className="shrink-0 text-[#1D4ED8]" aria-hidden="true" />
                      <span className="font-num min-w-0 flex-1">{prompt}</span>
                      <ArrowUpRight size={14} strokeWidth={1.5} className="shrink-0 text-zinc-500" aria-hidden="true" />
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>

        <div className="relative shrink-0 overflow-visible border-t border-zinc-200">
          {streaming && <div role="status" className="flex items-center gap-2 border-b border-zinc-200 bg-[#EFF6FF] px-3 py-2 text-xs text-[#1D4ED8]"><span className="size-1.5 shrink-0 rounded-full bg-[#1D4ED8] motion-safe:animate-pulse" /><span className="truncate">{activity}</span></div>}
          {(error || recoverySessionId !== null) && !deleteTarget && <div className="flex flex-wrap items-center gap-2 border-b border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800">
            {error && <p role="alert" className="min-w-0 flex-1 break-words">{error}</p>}
            {recoverySessionId !== null && <button type="button" className={secondaryButton} disabled={sessionBusy} onClick={() => void selectSession(recoverySessionId)}>重新读取会话</button>}
          </div>}
          <form onSubmit={(event) => { event.preventDefault(); void send(draft) }} className="mx-auto max-w-[58rem] p-3">
            <label htmlFor="team-composer" className="mb-1.5 block text-xs font-semibold text-zinc-700">投研指令</label>
            <div className="relative flex items-end gap-2 overflow-visible">
              {selectedMention && (
                <ul id="team-mentions" role="listbox" aria-label="指定投研成员" className="absolute bottom-full left-0 z-40 mb-2 w-48 rounded-lg border border-zinc-200 bg-white p-1 shadow-md" onMouseDown={(event) => event.preventDefault()}>
                  {matchingMentions.map(({ alias, role }) => {
                    const { icon: Icon, color } = agentMeta(role)
                    return (
                      <li key={alias} role="presentation">
                        <button id={`team-mention-${role}`} type="button" role="option" aria-selected={selectedMention.alias === alias} tabIndex={-1} onClick={() => insertMention(alias)} className={`flex min-h-9 w-full cursor-pointer items-center gap-2 rounded-md px-2 text-sm text-zinc-800 hover:bg-[#EFF6FF] ${selectedMention.alias === alias ? 'bg-[#EFF6FF]' : ''}`}>
                          <span className={`rounded p-1 ${color}`}><Icon size={14} strokeWidth={1.5} aria-hidden="true" /></span>{alias}
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
              <textarea id="team-composer" ref={composer} rows={2} disabled={!canCompose} value={draft} aria-autocomplete="list" aria-controls={selectedMention ? 'team-mentions' : undefined} aria-activedescendant={selectedMention ? `team-mention-${selectedMention.role}` : undefined} onChange={(event) => {
                setDraft(event.target.value)
                setMentionCaret(event.target.selectionStart)
                setMentionIndex(0)
              }} onSelect={(event) => setMentionCaret(event.currentTarget.selectionStart)} onBlur={() => setMentionCaret(null)} onKeyDown={handleComposerKey} placeholder="输入股票代码、排雷问题或回测指令" className="font-num max-h-36 min-h-12 min-w-0 flex-1 resize-y rounded-lg border border-zinc-200 bg-white px-2.5 py-2 text-sm leading-relaxed outline-none focus:border-[#1D4ED8] focus:ring-2 focus:ring-[#1D4ED8]/20 disabled:bg-slate-50" />
              {streaming ? (
                <button type="button" disabled={!canStop} onClick={() => { stream.current?.abort(); setActivity('正在停止协作') }} className="inline-flex min-h-10 shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-zinc-200 px-2.5 text-sm font-semibold text-zinc-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default disabled:opacity-50">
                  <Square size={14} strokeWidth={1.5} aria-hidden="true" /> 停止
                </button>
              ) : (
                <button type="submit" disabled={!draft.trim() || !canCompose} className={`${primaryButton} shrink-0`}><ArrowUp size={16} strokeWidth={1.5} aria-hidden="true" /> 发送</button>
              )}
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-zinc-500">
              <span>Enter 发送 · Shift+Enter 换行</span>
              <span className="inline-flex items-center gap-1"><AtSign size={12} strokeWidth={1.5} aria-hidden="true" /> 指定成员</span>
              {accountScopedStockView && <span>所选账户的持仓与纪律记录见「个股深度排雷」</span>}
            </div>
          </form>
        </div>
      </div>

      {showRightPane && (
        <>
          <button type="button" aria-label="关闭任务板与共享工作区" onClick={() => setShowRightPane(false)} className="absolute inset-0 z-10 rounded-xl bg-slate-900/15 xl:hidden" />
          <aside id="team-workspace" aria-label="任务板与共享工作区" className="absolute inset-y-0 right-0 z-20 flex w-72 max-w-[85%] shrink-0 flex-col overflow-y-auto overscroll-contain rounded-r-xl border-l border-zinc-200 bg-white xl:static">
            <section className="border-b border-zinc-200 px-3.5 py-3">
              <div className="flex min-h-8 items-center justify-between gap-2">
                <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-900"><ClipboardList size={17} strokeWidth={1.5} className="text-[#1D4ED8]" aria-hidden="true" /> 当前协作任务板</h2>
                <button type="button" className={`${iconButton} xl:hidden`} aria-label="关闭任务板与共享工作区" onClick={() => setShowRightPane(false)}><PanelRight size={17} strokeWidth={1.5} /></button>
              </div>
              {thought && <p className="mt-1.5 break-words text-xs leading-relaxed text-zinc-600">{thought}</p>}
              {tasks.length ? (
                <ol className="mt-2.5 space-y-2">
                  {tasks.map((task) => {
                    const { icon: Icon, color, label } = taskStates[task.status]
                    return (
                      <li key={task.id} className="flex items-start gap-2 rounded-lg border border-zinc-200 px-2.5 py-2">
                        <Icon size={15} strokeWidth={1.5} className={`mt-0.5 shrink-0 ${color}`} aria-hidden="true" />
                        <div className="min-w-0 flex-1 space-y-1 text-xs leading-relaxed">
                          <div className="flex flex-wrap justify-between gap-x-2"><span className="font-semibold text-zinc-800">{roster?.roster[task.agent]?.name || agentMeta(task.agent).name}</span><span className="text-zinc-500">{label}</span></div>
                          <p className="font-num break-words text-zinc-600">{task.instruction}</p>
                          {task.summary && <p className="font-num break-words text-zinc-500">{task.summary}</p>}
                        </div>
                      </li>
                    )
                  })}
                </ol>
              ) : !thought && <p className="mt-2 text-xs text-zinc-500">{streaming ? '等待任务安排' : '暂无协作任务'}</p>}
            </section>
            <section className="px-3.5 py-3">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-zinc-900"><FolderOpen size={17} strokeWidth={1.5} className="text-[#1D4ED8]" aria-hidden="true" /> 共享工作区</h2>
              {room?.artifacts.length ? (
                <ul className="mt-2.5 space-y-1.5">
                  {room.artifacts.map((artifact) => {
                    const type = artifactTypes[artifact.artifact_type]
                    const Icon = type?.icon || FolderOpen
                    return (
                      <li key={artifact.id}>
                        <button type="button" disabled={!type} onClick={() => openArtifact(artifact)} className="flex min-h-12 w-full items-center gap-2 rounded-lg border border-zinc-200 px-2.5 py-2 text-left enabled:cursor-pointer enabled:hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-[#1D4ED8]">
                          <Icon size={16} strokeWidth={1.5} className="shrink-0 text-[#1D4ED8]" aria-hidden="true" />
                          <span className="min-w-0 flex-1"><span className="block break-words text-xs font-semibold text-zinc-800">{artifact.title}</span><span className="text-xs text-zinc-500">{type?.label || '研究产物'}</span></span>
                          {type && <ArrowUpRight size={14} strokeWidth={1.5} className="shrink-0 text-zinc-500" aria-hidden="true" />}
                        </button>
                      </li>
                    )
                  })}
                </ul>
              ) : <p className="mt-2 text-xs text-zinc-500">暂无研究产物</p>}
            </section>
          </aside>
        </>
      )}
    </section>
  )
}
