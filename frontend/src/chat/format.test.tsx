import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { parseBlocks, parseInline } from './format'
import { FormattedAnswer } from './FormattedAnswer'
import type { Citation } from './types'

const c1: Citation = {
  n: 1,
  chunk_id: 'c1',
  document_id: 'd1',
  filename: 'manual.pdf',
  page_number: 4,
  section: null,
  snippet: 'text',
}

const cite = (c: Citation, key: string) => (
  <button key={key} type="button">
    [{c.n}]
  </button>
)

function show(text: string, citations: Citation[] | null = null) {
  return render(<FormattedAnswer text={text} citations={citations} renderCite={cite} />).container
}

describe('parseBlocks', () => {
  it('splits paragraphs on blank lines and keeps single line breaks', () => {
    expect(parseBlocks('One\ntwo\n\nThree')).toEqual([
      { type: 'p', text: 'One\ntwo' },
      { type: 'p', text: 'Three' },
    ])
  })

  it('reads * and - bullets as one flat list, also across blank lines', () => {
    expect(parseBlocks('Intro\n* a\n- b\n\n  * c\nAfter')).toEqual([
      { type: 'p', text: 'Intro' },
      { type: 'ul', items: ['a', 'b', 'c'] },
      { type: 'p', text: 'After' },
    ])
  })

  it('keeps the numbers the model wrote', () => {
    expect(parseBlocks('3. third\n7) seventh')).toEqual([
      {
        type: 'ol',
        items: [
          { n: 3, text: 'third' },
          { n: 7, text: 'seventh' },
        ],
      },
    ])
  })

  it('does not take bold at the start of a line for a bullet', () => {
    expect(parseBlocks('**Note** this')).toEqual([{ type: 'p', text: '**Note** this' }])
  })
})

describe('parseInline', () => {
  it('finds closed bold runs', () => {
    expect(parseInline('a **b** c')).toEqual([
      { bold: false, text: 'a ' },
      { bold: true, text: 'b' },
      { bold: false, text: ' c' },
    ])
  })

  it('leaves an unclosed ** as plain text, so streaming text never disappears', () => {
    expect(parseInline('a **bo')).toEqual([{ bold: false, text: 'a **bo' }])
    expect(parseInline('**')).toEqual([{ bold: false, text: '**' }])
  })
})

describe('FormattedAnswer', () => {
  it('renders paragraphs, bold, bullet and numbered lists', () => {
    const root = show('Hello **world**.\n\n- one\n- two\n\n2. second\n3. third')
    expect(root.querySelectorAll('p')).toHaveLength(1)
    expect(screen.getByText('world').tagName).toBe('STRONG')
    expect([...root.querySelectorAll('ul > li')].map((li) => li.textContent)).toEqual([
      'one',
      'two',
    ])
    const numbered = [...root.querySelectorAll('ol > li')] as HTMLLIElement[]
    expect(numbered.map((li) => li.value)).toEqual([2, 3])
  })

  it('shows every streamed prefix without losing text already shown', () => {
    const full = 'A **bold [1]** claim.\n\n1. item [1]'
    let previous = ''
    for (let i = 1; i <= full.length; i++) {
      const { container, unmount } = render(
        <FormattedAnswer text={full.slice(0, i)} citations={null} renderCite={cite} />,
      )
      const visible = (container.textContent ?? '').replace(/\*\*/g, '')
      const before = previous.replace(/\*\*/g, '')
      // Markers (** and "1. ") may turn into formatting; the words themselves stay.
      expect(visible.replace(/\s|1\./g, '')).toContain(before.replace(/\s|1\./g, '').slice(0, -1))
      previous = container.textContent ?? ''
      unmount()
    }
  })

  it('places citations inside bold text and list items once done', () => {
    const root = show('**Covered [1]**\n\n- part [1]\n1. step [1]', [c1])
    expect(root.querySelector('strong button')).toHaveTextContent('[1]')
    expect(root.querySelector('ul li button')).toHaveTextContent('[1]')
    expect(root.querySelector('ol li button')).toHaveTextContent('[1]')
  })

  it('shows no citation buttons while streaming', () => {
    const root = show('Covered [1]', null)
    expect(root.querySelector('button')).toBeNull()
    expect(root).toHaveTextContent('Covered [1]')
  })

  it.each([
    '<img src=x onerror=alert(1)>',
    '![x](https://evil.example/a.png)',
    '[x](https://evil.example)',
    '<a href="https://evil.example">x</a>',
    '`code` and | table | row |\n# Heading',
  ])('keeps %s as literal text with no img or a elements', (text) => {
    const root = show(text, [c1])
    expect(root.querySelector('img, a, script, code, table, h1')).toBeNull()
    expect(root.textContent?.replace(/\s+/g, ' ')).toContain(text.split('\n')[0])
  })
})
