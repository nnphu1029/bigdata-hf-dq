import i18n from '../../app/i18n'

const numberFormatters = {
  vi: new Intl.NumberFormat('vi-VN'),
  en: new Intl.NumberFormat('en-US'),
}

const decimalFormatters = {
  vi: new Intl.NumberFormat('vi-VN', {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  }),
  en: new Intl.NumberFormat('en-US', {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  }),
}

const dateFormatters = {
  vi: new Intl.DateTimeFormat('vi-VN', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }),
  en: new Intl.DateTimeFormat('en-GB', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }),
}

function language(): 'vi' | 'en' {
  return i18n.resolvedLanguage === 'en' ? 'en' : 'vi'
}

export function formatNumber(value: number | null) {
  return value === null
    ? i18n.t('Unknown')
    : numberFormatters[language()].format(value)
}

export function formatBytes(bytes: number) {
  if (bytes === 0) return '0 B'

  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']

  const index = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    units.length - 1,
  )

  const value = bytes / 1024 ** index

  const formatted = index
    ? decimalFormatters[language()].format(value)
    : numberFormatters[language()].format(value)

  return `${formatted} ${units[index]}`
}

export function formatDate(value: string) {
  const date = new Date(value)

  return Number.isNaN(date.getTime())
    ? i18n.t('Unknown')
    : dateFormatters[language()].format(date)
}
