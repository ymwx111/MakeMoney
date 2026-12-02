const listItem = /^(?:(\d+)[.)]|[-*+])\s+(.+)$/
const headingMarker = /^(#{1,6})\s+(.+)$/
const headings = ['h1', 'h2', 'h3', 'h4', 'h5', 'h6'] as const
const horizontalRule = /^(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})$/
const quoteMarker = /^>\s?/

function tableCells(line: string) {
  const cells = line.split(/(?<!\\)\|/)
  if (cells.length < 2) return []
  if (cells[0] === '') cells.shift()
  if (cells[cells.length - 1] === '') cells.pop()
  return cells.map((cell) => cell.trim().replace(/\\\|/g, '|'))
}

function tableHeader(line: string, nextLine: string) {
  const headers = tableCells(line)
  const divider = tableCells(nextLine)
  if (!headers.length || divider.length !== headers.length || !divider.every((cell) => /^:?-+:?$/.test(cell))) return null
  const alignment = divider.map((cell) => cell.endsWith(':') ? (cell.startsWith(':') ? 'center' : 'right') : 'left')
  return { headers, alignment }
}

function renderInline(text: string) {
  return text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__)/g).map((part, index) => {
    if (index % 2 === 0) return part
    if (part.startsWith('`')) {
      return <code key={index} className="rounded bg-slate-100 px-1 text-[0.9em]">{part.slice(1, -1)}</code>
    }
    return <strong key={index} className="font-semibold text-zinc-900">{renderInline(part.slice(2, -2))}</strong>
  })
}

export function MarkdownView({ text }: { text: string }) {
  const lines = text.split(/\r?\n/).map((line) => line.trim())
  const blocks = []
  for (let index = 0; index < lines.length;) {
    const line = lines[index]
    const start = index++
    if (!line) continue
    if (horizontalRule.test(line)) {
      blocks.push(<hr key={start} className="my-2 border-zinc-200" />)
      continue
    }
    const heading = headingMarker.exec(line)
    if (heading) {
      const Heading = headings[heading[1].length - 1]
      blocks.push(<Heading key={start} className="font-semibold text-zinc-900">{renderInline(heading[2].replace(/\s+#+$/, ''))}</Heading>)
      continue
    }
    const firstItem = listItem.exec(line)
    if (firstItem) {
      const List = firstItem[1] ? 'ol' : 'ul'
      const items = [firstItem[2]]
      while (index < lines.length) {
        const nextItem = listItem.exec(lines[index])
        if (!nextItem || horizontalRule.test(lines[index]) || Boolean(nextItem[1]) !== Boolean(firstItem[1])) break
        items.push(nextItem[2])
        index++
      }
      blocks.push(
        <List key={start} start={firstItem[1] ? Number(firstItem[1]) : undefined} className={List === 'ol' ? 'list-decimal pl-5' : 'list-disc pl-5'}>
          {items.map((item, itemIndex) => <li key={itemIndex}>{renderInline(item)}</li>)}
        </List>,
      )
      continue
    }
    if (quoteMarker.test(line)) {
      while (lines[index] && quoteMarker.test(lines[index])) index++
      const quote = lines.slice(start, index).map((item) => item.replace(quoteMarker, '')).join('\n')
      blocks.push(
        <blockquote key={start} className="whitespace-pre-line rounded-r-md border-l-2 border-blue-400 bg-slate-50 px-3 py-1.5 text-zinc-600">
          {renderInline(quote)}
        </blockquote>,
      )
      continue
    }
    const table = tableHeader(line, lines[index] ?? '')
    if (table) {
      const rows = []
      index++
      while (lines[index] && !horizontalRule.test(lines[index]) && !headingMarker.test(lines[index]) && !listItem.test(lines[index]) && !quoteMarker.test(lines[index])) {
        const cells = tableCells(lines[index])
        if (!cells.length) break
        rows.push(cells)
        index++
      }
      blocks.push(
        <div key={start} tabIndex={0} role="region" aria-label="数据表" className="my-2 overflow-x-auto rounded-lg border border-zinc-200 focus-visible:outline-2 focus-visible:outline-[#1D4ED8]">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-zinc-900">
              <tr>{table.headers.map((cell, column) => <th key={column} scope="col" style={{ textAlign: table.alignment[column] }} className="whitespace-nowrap px-3 py-2 font-semibold">{renderInline(cell)}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex} className="border-t border-zinc-200">
                  {table.headers.map((_, column) => <td key={column} style={{ textAlign: table.alignment[column] }} className="px-3 py-2 align-top">{renderInline(row[column] ?? '')}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      )
      continue
    }
    while (lines[index] && !horizontalRule.test(lines[index]) && !headingMarker.test(lines[index]) && !listItem.test(lines[index]) &&
      !quoteMarker.test(lines[index]) && !tableHeader(lines[index], lines[index + 1] ?? '')) index++
    blocks.push(<p key={start} className="whitespace-pre-line">{renderInline(lines.slice(start, index).join('\n'))}</p>)
  }
  return <div className="min-w-0 space-y-2 break-words text-sm leading-relaxed text-zinc-700">{blocks}</div>
}
