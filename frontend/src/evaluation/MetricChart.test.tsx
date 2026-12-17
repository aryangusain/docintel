import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { MetricChart } from './MetricChart'

describe('MetricChart', () => {
  it('gives every value as text, missing as missing, never 0', () => {
    render(
      <MetricChart
        title="Recall@5"
        data={[
          { name: 'dense', value: 0.99 },
          { name: '+rrf', value: 0 },
          { name: '+dedup', value: null },
        ]}
      />,
    )
    const items = screen.getAllByRole('listitem').map((li) => li.textContent)
    expect(items).toEqual(['dense: 0.990', '+rrf: 0.000', '+dedup: missing'])
    expect(screen.getByText('Recall@5')).toBeInTheDocument()
  })
})
