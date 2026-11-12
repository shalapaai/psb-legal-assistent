import { useEffect, useReducer, useRef } from 'react'
import type { Answer, Query } from '../../shared/contracts'
import { fixtureMode } from '../../shared/api/config'
import { loadSourceContext, type SourceContext } from '../../shared/api/source-context'

export type ContextState = { status: 'ready'; context: SourceContext }
  | { status: 'loading' | 'unavailable' | 'demonstration' }

interface SourceTurn { query: Query; answer?: Answer }
interface Slot { query: Query; answer: Answer; state: ContextState; abort: () => void }

/** One snapshot per answer, never a document-wide cache across event dates. */
export function useSourceContexts(turns: SourceTurn[]) {
  const slots = useRef(new Map<string, Slot>())
  const [, refresh] = useReducer(n => n + 1, 0)
  useEffect(() => {
    if (fixtureMode) return
    for (const [id, slot] of slots.current) {
      if (!turns.some(t => t.query === slot.query && t.answer === slot.answer)) {
        slots.current.delete(id)
        slot.abort()
      }
    }
    for (const { query, answer } of turns) {
      if (!answer?.sources.length || slots.current.has(query.request_id)) continue
      const controller = new AbortController()
      const timer = setTimeout(() => controller.abort(), 10_000)
      const slot: Slot = { query, answer, state: { status: 'loading' },
        abort: () => { clearTimeout(timer); controller.abort() } }
      slots.current.set(query.request_id, slot)
      const update = (state: ContextState) => {
        if (slots.current.get(query.request_id) === slot) { slot.state = state; refresh() }
      }
      const documentIds = [...new Set(answer.sources.map(s => s.document_id))]
      void loadSourceContext(query, documentIds, controller.signal).then(context => {
        if (!controller.signal.aborted) update({ status: 'ready', context })
      }).catch(() => update({ status: 'unavailable' })).finally(() => clearTimeout(timer))
    }
  }, [turns])
  useEffect(() => () => {
    const previous = [...slots.current.values()]
    slots.current.clear()
    previous.forEach(slot => slot.abort())
  }, [])
  return (query: Query, answer: Answer): ContextState => {
    if (fixtureMode) return { status: 'demonstration' }
    const slot = slots.current.get(query.request_id)
    return slot?.query === query && slot.answer === answer ? slot.state : { status: 'loading' }
  }
}
