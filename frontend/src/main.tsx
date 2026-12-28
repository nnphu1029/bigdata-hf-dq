import '@fontsource-variable/inter'
import '@fontsource-variable/jetbrains-mono'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App'
import { loadRuntimeConfig } from './app/runtime-config'

const root = createRoot(document.getElementById('root')!)

loadRuntimeConfig()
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
          Configuration error
        </h1>
        <p>Unable to initialize MedHarmoniQ.</p>
        <button onClick={() => window.location.reload()}>
          Retry
        </button>
      </main>,
    )
  })
