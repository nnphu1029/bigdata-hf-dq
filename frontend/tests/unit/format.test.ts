import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import i18n, { i18nReady } from '../../src/app/i18n'
import {
  formatNumber,
  formatBytes,
  formatDate,
} from '../../src/shared/utils/format'

beforeAll(async () => {
  await i18nReady
})

describe.each([
  {
    lang: 'vi',
    locale: 'vi-VN',
    number: '1.000.000',
    kib: '2,0 KiB',
    mib: '1,0 MiB',
    unknown: 'Chưa xác định',
  },
  {
    lang: 'en',
    locale: 'en-GB',
    number: '1,000,000',
    kib: '2.0 KiB',
    mib: '1.0 MiB',
    unknown: 'Unknown',
  },
])('Display formatting ($lang)', config => {
  beforeEach(async () => {
    await i18n.changeLanguage(config.lang)
  })

  it('formats large record counts', () => {
    expect(formatNumber(1000000)).toBe(config.number)
  })

  it('formats empty storage', () => {
    expect(formatBytes(0)).toBe('0 B')
  })

  it('formats binary storage units', () => {
    expect(formatBytes(2048)).toBe(config.kib)
    expect(formatBytes(1048576)).toBe(config.mib)
  })

  it('handles invalid dates', () => {
    expect(formatDate('invalid')).toBe(config.unknown)
  })

  it('formats unknown record counts', () => {
    expect(formatNumber(null)).toBe(config.unknown)
  })

  it('formats valid dates', () => {
    const value = '2026-12-28T12:00:00Z'
    const expected = new Intl.DateTimeFormat(config.locale, {
      dateStyle: 'medium',
      timeStyle: 'short',
    }).format(new Date(value))

    expect(formatDate(value)).toBe(expected)
  })
})

it('updates formatting when switching languages', async () => {
  await i18n.changeLanguage('vi')
  expect(formatNumber(1000000)).toBe('1.000.000')

  await i18n.changeLanguage('en')
  expect(formatNumber(1000000)).toBe('1,000,000')

  await i18n.changeLanguage('vi')
  expect(formatNumber(1000000)).toBe('1.000.000')
})
