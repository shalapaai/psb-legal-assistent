import { useEffect, useRef, useState } from 'react'
import type { Answer, Query } from '../../shared/contracts'
import { createChatApi, technicalError } from './api'

export interface Turn {
  query: Query
  answer?: Answer
  state: 'loading' | 'complete' | 'cancelled'
}

export function useChat(scenario: string) {
  const [turns, setTurns] = useState<Turn[]>([])
  const active = useRef<AbortController | null>(null)
  const generation = useRef(0)
  const api = useRef(createChatApi())

  function cancel() {
    generation.current += 1
    active.current?.abort()
    active.current = null
    setTurns(old => old.map(turn => turn.state === 'loading' ? { ...turn, state: 'cancelled' } : turn))
  }

  function reset() {
    cancel()
    setTurns([])
  }

  useEffect(() => () => {
    generation.current += 1
    active.current?.abort()
  }, [])

  async function request(query: Query, retry: boolean) {
    if (active.current) return
    const controller = new AbortController()
    const version = ++generation.current
    active.current = controller
    setTurns(old => retry
      ? old.map(turn => turn.query.request_id === query.request_id
        ? { query, state: 'loading' } : turn)
      : [...old, { query, state: 'loading' }])
    try {
      const answer = await api.current.answer(query, scenario, controller.signal)
      if (controller.signal.aborted || version !== generation.current) return
      if (answer.request_id !== query.request_id) throw new Error('Mismatched request')
      setTurns(old => old.map(turn => turn.query.request_id === query.request_id
        ? { query, answer, state: 'complete' } : turn))
    } catch {
      if (controller.signal.aborted || version !== generation.current) return
      setTurns(old => old.map(turn => turn.query.request_id === query.request_id
        ? { query, answer: technicalError(query), state: 'complete' } : turn))
    } finally {
      if (version === generation.current) active.current = null
    }
  }

  function send(question: string) {
    if (!question.trim() || active.current) return
    const history: Query['history'] = turns.flatMap(turn => turn.answer && turn.answer.status !== 'technical_error'
      ? [{ role: 'user' as const, content: turn.query.question },
        { role: 'assistant' as const, content: turn.answer.answer_text }]
      : [])
    const query: Query = { request_id: crypto.randomUUID(), question: question.trim(),
      history, event_date: null, document_ids: [] }
    while (query.history.length && new TextEncoder().encode(JSON.stringify(query)).length > 100_000) {
      query.history.splice(0, 2)
    }
    void request(query, false)
  }

  return { turns, send, retry: (query: Query) => void request(query, true), cancel, reset,
    pending: turns.some(turn => turn.state === 'loading') }
}
