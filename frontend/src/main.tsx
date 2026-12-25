import React from 'react'
import ReactDOM from 'react-dom/client'

import { App } from '@/app/App'
import { initThemePreference } from '@/lib/chrome/theme-preferences'
import '@/styles/globals.css'

initThemePreference()

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
