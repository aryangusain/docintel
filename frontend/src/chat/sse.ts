export interface SSEEvent {
  event: string
  data: string
}

/**
 * Server-Sent Events from a fetch body. Handles UTF-8 split across chunks, \n, \r\n and \r line
 * ends (also split across chunks), multi-line data and comments. Dispatches only on a blank
 * line, so a trailing partial event is dropped, as the SSE spec requires.
 */
export async function* readSSE(body: ReadableStream<Uint8Array>): AsyncGenerator<SSEEvent> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let event = ''
  let data: string[] = []
  try {
    for (;;) {
      const { value, done } = await reader.read()
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true })
      let start = 0
      for (let i = 0; i < buffer.length; i++) {
        const ch = buffer[i]
        if (ch !== '\n' && ch !== '\r') continue
        if (ch === '\r' && i === buffer.length - 1 && !done) break // may be the \r of a \r\n
        const line = buffer.slice(start, i)
        if (ch === '\r' && buffer[i + 1] === '\n') i++
        start = i + 1
        if (line === '') {
          if (data.length > 0) yield { event: event || 'message', data: data.join('\n') }
          event = ''
          data = []
        } else if (!line.startsWith(':')) {
          const colon = line.indexOf(':')
          const field = colon < 0 ? line : line.slice(0, colon)
          let fieldValue = colon < 0 ? '' : line.slice(colon + 1)
          if (fieldValue.startsWith(' ')) fieldValue = fieldValue.slice(1)
          if (field === 'event') event = fieldValue
          else if (field === 'data') data.push(fieldValue)
        }
      }
      buffer = buffer.slice(start)
      if (done) return
    }
  } finally {
    // Stops the download when the caller stops early (done, error, Stop).
    reader.cancel().catch(() => {})
  }
}
