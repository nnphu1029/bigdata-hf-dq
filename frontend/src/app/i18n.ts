import i18n from 'i18next'
import vi from '../locales/vi/translation.json'
import en from '../locales/en/translation.json'
import { initReactI18next } from 'react-i18next'

function readLanguage(): 'vi' | 'en' {
  try {
    return localStorage.getItem('medharmoniq-language') === 'en'
      ? 'en'
      : 'vi'
  } catch {
    return 'vi'
  }
}

const language = readLanguage()

export const i18nReady = i18n
  .use(initReactI18next)
  .init({
    lng: language,
    fallbackLng: 'vi',
    keySeparator: false,
    nsSeparator: false,
    supportedLngs: ['vi', 'en'],
    resources: {
      vi: { translation: vi },
      en: { translation: en },
    },
    interpolation: {
      escapeValue: false,
    },
  })

document.documentElement.lang = language

i18n.on('languageChanged', lng => {
  try {
    localStorage.setItem('medharmoniq-language', lng)
  } catch {
    // Language switching remains available without browser storage.
  }
  document.documentElement.lang = lng
})

export default i18n
