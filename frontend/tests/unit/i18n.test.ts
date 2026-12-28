import { beforeAll, afterEach, describe, expect, it } from 'vitest'
import i18n, { i18nReady } from '../../src/app/i18n'
import vi from '../../src/locales/vi/translation.json'
import en from '../../src/locales/en/translation.json'

beforeAll(async () => {
  await i18nReady
})

afterEach(async () => {
  await i18n.changeLanguage('vi')
})

describe('Bilingual interface', () => {
  it('provides matching translation dictionaries', () => {
    expect(Object.keys(vi).sort())
      .toEqual(Object.keys(en).sort())
  })

  it('provides non-empty translations', () => {
    for (const dictionary of [vi, en]) {
      for (const value of Object.values(dictionary)) {
        expect(value.trim().length).toBeGreaterThan(0)
      }
    }
  })

  it('switches between Vietnamese and English', async () => {
    await i18n.changeLanguage('vi')
    expect(i18n.t('Overview')).toBe('Tổng quan')

    await i18n.changeLanguage('en')
    expect(i18n.t('Overview')).toBe('Overview')
  })

  it('persists language selection', async () => {
    await i18n.changeLanguage('en')
    expect(localStorage.getItem('medharmoniq-language'))
      .toBe('en')

    await i18n.changeLanguage('vi')
    expect(localStorage.getItem('medharmoniq-language'))
      .toBe('vi')
  })

  it('synchronizes the document language', async () => {
    await i18n.changeLanguage('en')
    expect(document.documentElement.lang).toBe('en')

    await i18n.changeLanguage('vi')
    expect(document.documentElement.lang).toBe('vi')
  })

  it('interpolates translated pagination labels', async () => {
    await i18n.changeLanguage('vi')

    expect(i18n.t('{{start}} – {{end}} of {{total}} batches', {
      start: 1,
      end: 10,
      total: 20,
    })).toBe('1 – 10 trên 20 lô')
  })
})
