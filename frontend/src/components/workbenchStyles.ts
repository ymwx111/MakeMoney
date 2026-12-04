export const primaryButton = 'inline-flex min-h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg bg-[#1D4ED8] px-3.5 py-2 text-sm font-medium text-white transition-colors hover:bg-[#1E40AF] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default disabled:opacity-50'
export const secondaryButton = 'inline-flex min-h-9 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm font-medium text-zinc-700 transition-colors hover:bg-slate-50 hover:text-[#1D4ED8] focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default disabled:opacity-50'
const fieldBase = 'mt-1.5 block w-full rounded-lg border border-zinc-200 bg-white pl-3 text-sm font-normal text-zinc-900 outline-none focus:border-[#1D4ED8] focus:ring-2 focus:ring-blue-600/20'
export const fieldClass = `${fieldBase} py-2 pr-3`
export const selectClass = 'mt-1.5 w-full min-w-0 max-w-full rounded-lg border border-zinc-200 bg-white px-3 py-2 text-sm font-normal text-zinc-900 outline-none focus:border-[#1D4ED8] focus:ring-2 focus:ring-blue-600/20'
export const tabClass = (active: boolean) => `min-h-10 cursor-pointer rounded-t-lg border-b-2 px-3 py-2 text-left text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[#1D4ED8] ${active ? 'border-[#1D4ED8] bg-blue-50 text-[#1D4ED8]' : 'border-transparent text-zinc-600 hover:bg-slate-50'}`
export const panelClass = 'min-w-0 rounded-xl border border-zinc-200 bg-white shadow-[0_1px_2px_rgba(15,23,42,0.04)]'

export const buttonBase = 'inline-flex min-h-8 cursor-pointer items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-[#1D4ED8] disabled:cursor-default disabled:opacity-50'
export const buttonClass = `${buttonBase} border-zinc-200 bg-white text-zinc-700 hover:bg-slate-50 hover:text-[#1D4ED8]`
export const cardClass = 'min-w-0 space-y-3 rounded-xl border border-zinc-200 bg-white p-3.5 shadow-[0_1px_2px_rgba(15,23,42,0.04)]'
