import '@fontsource-variable/inter'
import '@fontsource-variable/jetbrains-mono'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App'
import i18n, { i18nReady } from './app/i18n'
import { loadRuntimeConfig } from './app/runtime-config'

const root = createRoot(document.getElementById('root')!)

Promise.all([loadRuntimeConfig(), i18nReady])
  .then(() => {
    root.render(
      <StrictMode>
        <App />
      </StrictMode>,
    )
  })
  .catch(() => {
    root.render(
      <main className="p-8">
        <h1 className="text-xl font-semibold">
          {i18n.t('Configuration error')}
        </h1>
        <p>{i18n.t('Unable to initialize MedHarmoniQ.')}</p>
        <button onClick={() => window.location.reload()}>
          {i18n.t('Retry')}
        </button>
      </main>,
    )
  })
