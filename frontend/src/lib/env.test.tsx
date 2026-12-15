import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SetupMessage } from '../SetupMessage'
import { envProblems } from './env'

describe('envProblems', () => {
  it('accepts a complete config', () => {
    expect(
      envProblems({ VITE_SUPABASE_URL: 'https://x.supabase.co', VITE_SUPABASE_ANON_KEY: 'k' }),
    ).toEqual([])
  })

  it('names each missing or invalid value', () => {
    expect(envProblems({})).toEqual([
      'VITE_SUPABASE_URL is not set.',
      'VITE_SUPABASE_ANON_KEY is not set.',
    ])
    expect(envProblems({ VITE_SUPABASE_URL: 'not a url', VITE_SUPABASE_ANON_KEY: ' ' })).toEqual([
      'VITE_SUPABASE_URL is not a valid URL.',
      'VITE_SUPABASE_ANON_KEY is not set.',
    ])
  })

  it('renders a readable setup message', () => {
    render(<SetupMessage problems={['VITE_SUPABASE_URL is not set.']} />)
    expect(screen.getByRole('heading', { name: 'DocIntel needs setup' })).toBeInTheDocument()
    expect(screen.getByText('VITE_SUPABASE_URL is not set.')).toBeInTheDocument()
  })
})
