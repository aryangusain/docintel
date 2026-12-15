/**
 * The only formatting answers may use: paragraphs, **bold**, flat bullet lists (* or -) and
 * flat numbered lists. Everything else (links, images, HTML, code, tables, headings) stays
 * literal text. Safe on partial input: an unclosed ** stays as text until it closes.
 */

export type Block =
  | { type: 'p'; text: string }
  | { type: 'ul'; items: string[] }
  | { type: 'ol'; items: { n: number; text: string }[] }

export interface InlinePart {
  bold: boolean
  text: string
}

const BULLET = /^\s*[*-]\s+(.*)$/
const NUMBERED = /^\s*(\d{1,4})[.)]\s+(.*)$/

export function parseBlocks(text: string): Block[] {
  const blocks: Block[] = []
  let paragraph: string[] = []
  const flush = () => {
    if (paragraph.length > 0) blocks.push({ type: 'p', text: paragraph.join('\n') })
    paragraph = []
  }
  for (const line of text.split(/\r\n|\r|\n/)) {
    const bullet = BULLET.exec(line)
    const numbered = bullet ? null : NUMBERED.exec(line)
    if (line.trim() === '') {
      flush() // a blank line ends a paragraph; list items around it stay one list
    } else if (bullet || numbered) {
      flush()
      const last = blocks[blocks.length - 1]
      if (bullet) {
        if (last?.type === 'ul') last.items.push(bullet[1])
        else blocks.push({ type: 'ul', items: [bullet[1]] })
      } else if (numbered) {
        const item = { n: Number(numbered[1]), text: numbered[2] }
        if (last?.type === 'ol') last.items.push(item)
        else blocks.push({ type: 'ol', items: [item] })
      }
    } else {
      paragraph.push(line)
    }
  }
  flush()
  return blocks
}

const BOLD = /\*\*(?=\S)(.+?)(?<=\S)\*\*/g

/** Splits **bold** runs; an unmatched ** stays as literal text. */
export function parseInline(text: string): InlinePart[] {
  const parts: InlinePart[] = []
  let pos = 0
  for (const match of text.matchAll(BOLD)) {
    if (match.index > pos) parts.push({ bold: false, text: text.slice(pos, match.index) })
    parts.push({ bold: true, text: match[1] })
    pos = match.index + match[0].length
  }
  if (pos < text.length) parts.push({ bold: false, text: text.slice(pos) })
  return parts
}
