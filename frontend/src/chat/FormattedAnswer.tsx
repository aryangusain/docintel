import { Fragment, type ReactNode } from 'react'
import { segmentAnswer } from './citations'
import { parseBlocks, parseInline } from './format'
import type { Citation } from './types'

interface Props {
  text: string
  /** null while streaming: citations become buttons only once the answer is done. */
  citations: Citation[] | null
  renderCite: (citation: Citation, key: string) => ReactNode
}

/** Answer text with the allowed formatting, built from React elements and text nodes only. */
export function FormattedAnswer({ text, citations, renderCite }: Props) {
  const inline = (value: string, key: string): ReactNode =>
    parseInline(value).map((part, i) => {
      const content = citations
        ? segmentAnswer(part.text, citations).map((seg, j) =>
            seg.type === 'text' ? seg.text : renderCite(seg.citation, `${key}-${i}-${j}`),
          )
        : part.text
      return part.bold ? (
        <strong key={i} className="font-semibold">
          {content}
        </strong>
      ) : (
        <Fragment key={i}>{content}</Fragment>
      )
    })

  return (
    <div className="space-y-3.5 text-base leading-[1.7]">
      {parseBlocks(text).map((block, b) => {
        if (block.type === 'p') {
          return (
            <p key={b} className="whitespace-pre-wrap">
              {inline(block.text, `${b}`)}
            </p>
          )
        }
        if (block.type === 'ul') {
          return (
            <ul key={b} className="list-disc space-y-2.5 pl-6 marker:text-muted">
              {block.items.map((item, i) => (
                <li key={i} className="pl-1">
                  {inline(item, `${b}-${i}`)}
                </li>
              ))}
            </ul>
          )
        }
        return (
          <ol key={b} className="list-decimal space-y-2.5 pl-7 marker:text-muted">
            {block.items.map((item, i) => (
              // value keeps the number the model wrote.
              <li key={i} value={item.n} className="pl-1">
                {inline(item.text, `${b}-${i}`)}
              </li>
            ))}
          </ol>
        )
      })}
    </div>
  )
}
