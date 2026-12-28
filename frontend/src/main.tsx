import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { IS_ANNA } from './lib/runtime'
import { connectAnna } from './lib/annaStore'
import './styles.css'

const root = createRoot(document.getElementById('root') as HTMLElement)

async function boot(): Promise<void> {
  // Anna: connect the host SDK (APS storage, theme events) before the first
  // render so ensureLoaded() can hydrate durable job state during boot.
  if (IS_ANNA) await connectAnna()
  root.render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
}

void boot()
