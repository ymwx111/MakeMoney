import { CheckCircle2, AlertTriangle, ShieldAlert } from 'lucide-react'
import type { RiskCheckItem } from '../api/client'

export function RiskChecks({ checks }: { checks: RiskCheckItem[] }) {
  if (!checks || checks.length === 0) return null
  return (
    <div className="space-y-1.5 rounded-lg border border-zinc-200 bg-slate-50/80 p-2.5">
      <div className="text-[11px] font-semibold uppercase tracking-wide text-zinc-500">
        硬风控确定性校验
      </div>
      {checks.map((c, idx) => (
        <div key={idx} className="flex items-start gap-2 text-xs">
          {c.status === 'PASS' && <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />}
          {c.status === 'WARN' && <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" />}
          {c.status === 'BLOCK' && <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-600" />}
          <div className="min-w-0 leading-relaxed">
            <span className="font-medium text-zinc-800">{c.rule}：</span>
            <span className={c.status === 'BLOCK' ? 'text-red-700' : 'text-zinc-600'}>{c.detail}</span>
          </div>
        </div>
      ))}
    </div>
  )
}
