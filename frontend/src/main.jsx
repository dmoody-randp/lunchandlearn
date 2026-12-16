import React from 'react'
import {createRoot} from 'react-dom/client'
import App from './App.jsx'
import {api, MOCK} from './lib/client.js'
import {hasSession, saveSession} from './lib/session.js'
import {parseMagicToken} from './lib/magic.js'
import './styles.css'

async function boot() {
  // Mock mode: sign in automatically so the full flow runs with no backend, unless
  // a magic link is being tested (#/magic?token=...).
  if (MOCK && !hasSession() && !parseMagicToken(window.location.hash)) {
    saveSession(await api.redeem('mock-demo'))
  }
  // Deliberately no <StrictMode>: a magic token is single-use-ish and must be redeemed once.
  createRoot(document.getElementById('root')).render(<App />)
}

boot()
