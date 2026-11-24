import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
// Iadi's stylesheets, in her order, then the engine app's additions (marks, banner, tables).
import './index.css'
import './styles/additions.css'
import './styles/dark.css'
import './styles/brand.css'
import './styles/changes.css'
import './styles/engine.css'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
