import { describe, expect, it } from 'vitest'
import { readSSE, type SSEEvent } from './sse'

function streamOf(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      chunks.forEach((c) => controller.enqueue(c))
      controller.close()
    },
  })
}

async function collect(chunks: Uint8Array[]): Promise<SSEEvent[]> {
  const out: SSEEvent[] = []
  for await (const e of readSSE(streamOf(chunks))) out.push(e)
  return out
}

const enc = new TextEncoder()

describe('readSSE', () => {
  const text =
    'event: token\r\ndata: {"text":"Café 👩‍💻 ok"}\r\n\r\n' +
    ': keep-alive comment\n\n' +
    'event: token\rdata: line one\rdata: line two\r\r' +
    'event: done\ndata:{"citations":[]}\n\n'
  const expected: SSEEvent[] = [
    { event: 'token', data: '{"text":"Café 👩‍💻 ok"}' },
    { event: 'token', data: 'line one\nline two' },
    { event: 'done', data: '{"citations":[]}' },
  ]

  it('parses events, CRLF/CR/LF, multi-line data and comments', async () => {
    expect(await collect([enc.encode(text)])).toEqual(expected)
  })

  it('gives the same events however the bytes are split', async () => {
    const bytes = enc.encode(text)
    for (let i = 0; i <= bytes.length; i++) {
      expect(await collect([bytes.slice(0, i), bytes.slice(i)])).toEqual(expected)
    }
    expect(await collect([...bytes].map((b) => Uint8Array.of(b)))).toEqual(expected)
  })

  it('drops a trailing event without its blank line', async () => {
    const events = await collect([enc.encode('event: token\ndata: a\n\nevent: done\ndata: b\n')])
    expect(events).toEqual([{ event: 'token', data: 'a' }])
  })

  it('defaults the event name to message', async () => {
    expect(await collect([enc.encode('data: x\n\n')])).toEqual([{ event: 'message', data: 'x' }])
  })
})
