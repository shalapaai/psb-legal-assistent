import { useEffect, useState } from 'react'
import { apiMode } from '../../shared/api/config'

export type ServiceStatus = 'checking' | 'ready' | 'no-model' | 'unreachable'

export function useServiceStatus(): [ServiceStatus, () => void] {
  const live = apiMode === 'live'
  const [status, setStatus] = useState<ServiceStatus>(live ? 'checking' : 'ready')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!live) return
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), 8_000)
    setStatus('checking')
    fetch('/api/health', { signal: controller.signal })
      .then(response => response.ok ? response.json() : Promise.reject(new Error('health')))
      .then(body => setStatus(body?.answer_service_configured === true ? 'ready' : 'no-model'))
      .catch(() => { if (!controller.signal.aborted) setStatus('unreachable') })
      .finally(() => clearTimeout(timer))
    return () => { clearTimeout(timer); controller.abort() }
  }, [live, attempt])
  return [status, () => setAttempt(n => n + 1)]
}
