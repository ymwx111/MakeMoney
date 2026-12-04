import { fmtPct, fmtYuan, type ArmedCondition, type ExecutionMode, type MonitorRule, type MonitorRuleInput, type OrderIntent, type MonitorRuleType } from './api/client'

export const executionLabels: Record<ExecutionMode, string> = {
  NOTIFY_ONLY: '仅推送提醒',
  PAPER_AUTO: '模拟全自动',
}

export const monitorStatusLabels: Record<MonitorRule['status'], string> = {
  ACTIVE: '监控中', PAUSED: '已暂停', TRIGGERED: '已触发',
}

export const armedKindLabels: Record<ArmedCondition['rule_kind'], string> = {
  HARD_STOP_LOSS: '硬止损',
  TRAILING_TAKE_PROFIT: '移动止盈',
}

export const armedStatusLabels: Record<ArmedCondition['status'], string> = {
  ARMED: '已启用', PAUSED: '已暂停', TRIGGERED: '已触发', EXPIRED: '已到期', REVOKED: '已撤销',
}

export const armedPauseLabels: Record<string, string> = {
  SLEEP_GAP: '休眠或断线造成监控缺口',
  CORPORATE_ACTION: '疑似除权或拆分',
  ABNORMAL_GAP: '行情异常跳空',
  STALE_QUOTE: '未取得有效实时行情',
  GRANT_MISMATCH: '当前参数与用户授权不一致',
  HOLDING_CHANGED: '目标账户持仓已变更',
}

export const conditionLabels: Record<MonitorRuleType, string> = {
  PRICE_BELOW: '跌破目标价', PRICE_ABOVE: '涨破目标价',
  CHANGE_PCT_BELOW: '日跌幅达到', CHANGE_PCT_ABOVE: '日涨幅达到',
  TRAILING_TAKE_PROFIT: '移动回撤止盈',
}

export const actionLabels: Record<MonitorRuleInput['action_side'], string> = {
  BUY: '买入', SELL: '卖出', ALERT: '仅提醒',
}

export function formatMonitorRuleText(text: string): string {
  return text.replace(/\b(?:PRICE_BELOW|PRICE_ABOVE|CHANGE_PCT_BELOW|CHANGE_PCT_ABOVE|TRAILING_TAKE_PROFIT)\b/g,
    (ruleType) => conditionLabels[ruleType as MonitorRuleType])
}

export function formatAlertMessage(message: string): string {
  return formatMonitorRuleText(message).replace(/已模拟成交 (BUY|SELL)\b/g,
    (_, side: 'BUY' | 'SELL') => `已模拟成交${actionLabels[side]}`)
}

export function monitorCondition(rule: Pick<MonitorRuleInput, 'rule_type' | 'threshold' | 'action_side' | 'quantity'>) {
  const { rule_type, threshold, action_side, quantity } = rule
  const condition = rule_type === 'PRICE_BELOW' ? '跌破' : rule_type === 'PRICE_ABOVE' ? '涨破' : conditionLabels[rule_type]
  const target = rule_type.startsWith('PRICE_') ? fmtYuan(threshold)
    : rule_type === 'TRAILING_TAKE_PROFIT' ? `${threshold}%` : fmtPct(threshold)
  return `${condition} ${target} · ${actionLabels[action_side]}${action_side === 'ALERT' ? '' : ` ${quantity} 股`}`
}

export const executionIntentLabels: Record<OrderIntent['status'], string> = {
  DRAFT: '草稿', AUTHORIZED: '已授权', RESERVED: '已预留', DISPATCHING: '发送中',
  ACKNOWLEDGED: '已受理', PART_FILLED: '部分成交', FILLED: '已成交', CANCEL_PENDING: '撤单中',
  CANCELED: '已撤单', REJECTED: '已拒绝', BLOCKED: '已拦截', UNKNOWN: '待核对',
}
