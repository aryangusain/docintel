import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/ibm-plex-sans'
import '@fontsource/ibm-plex-mono/400.css'
import './index.css'
import { envProblems } from './lib/env'
import { SetupMessage } from './SetupMessage'

const root = createRoot(document.getElementById('root')!)
const problems = envProblems(import.meta.env)

if (problems.length > 0) {
  root.render(<SetupMessage problems={problems} />)
} else {
  // Loaded only once the config is valid: importing the app creates the Supabase client.
  void import('./App').then(({ default: App }) =>
    root.render(
      <StrictMode>
        <App />
      </StrictMode>,
    ),
  )
}
