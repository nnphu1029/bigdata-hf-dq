import { describe, expect, it } from 'vitest'
import {
  formatNumber,
  formatBytes,
  formatDate,
} from '../../src/shared/utils/format'

describe('Display formatting', () => {
  it('formats large record counts', () => {
    expect(formatNumber(1000000)).toBe('1,000,000')
  })

  it('formats empty storage', () => {
    expect(formatBytes(0)).toBe('0 B')
  })

  it('formats binary storage units', () => {
    expect(formatBytes(2048)).toBe('2.0 KiB')
    expect(formatBytes(1048576)).toBe('1.0 MiB')
  })

  it('handles invalid dates', () => {
    expect(formatDate('invalid')).toBe('Unknown')
  })
})

it('formats unknown record counts', () => {
  expect(formatNumber(null)).toBe('Unknown')
})
