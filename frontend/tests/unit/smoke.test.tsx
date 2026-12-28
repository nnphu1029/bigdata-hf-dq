import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'

describe('Frontend smoke test', () => {
  it('renders a React component', () => {
    render(<h1>MedHarmoniQ V9</h1>)
    expect(
      screen.getByRole('heading', { name: 'MedHarmoniQ V9' })
    ).toBeInTheDocument()
  })
})
