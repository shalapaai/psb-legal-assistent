import { useEffect, useRef, useState } from 'react'
import type { Answer, Query } from '../../shared/contracts'
import { createChatApi, technicalError } from './api'
import { emptyChat, readHistory, writeHistory, type ChatHistory } from './history'
import { loadAnswerSources } from '../../shared/api/sources'
import { fixtureMode } from '../../shared/api/config'

export interface Turn {
  query: Query
  answer?: Answer
  state: 'loading' | 'complete' | 'cancelled'
}

export function useChat(scenario: string) {
  const [history, setHistory] = useState(() => readHistory(scenario))
  const historyRef = useRef(history)
  const initial = history.chats.find(chat => chat.id === history.activeId)!
  const [turns, setTurns] = useState<Turn[]>(initial.turns)
  const [storageError, setStorageError] = useState(false)
  const [, refreshSources] = useState(0)
  // Event handlers may run before the next render; never read an old conversation.
  const currentTurns = useRef<Turn[]>(initial.turns)
  const active = useRef<AbortController | null>(null)
  const generation = useRef(0)
  const api = useRef(createChatApi())

  function save(next: ChatHistory) {
    historyRef.current = next
    setHistory(next)
    setStorageError(!writeHistory(next))
  }

  function updateTurns(update: (previous: Turn[]) => Turn[]) {
    currentTurns.current = update(currentTurns.current)
    setTurns(currentTurns.current)
    const old = historyRef.current
    save({ ...old, chats: old.chats.map(chat => chat.id === old.activeId
      ? { ...chat, scenario, turns: currentTurns.current } : chat) })
  }

  function cancel() {
    generation.current += 1
    active.current?.abort()
    active.current = null
    updateTurns(old => old.map(turn => turn.state === 'loading' ? { ...turn, state: 'cancelled' } : turn))
  }

  function activate(id: string) {
    if (id === historyRef.current.activeId) return
    cancel()
    const old = historyRef.current
    const chat = old.chats.find(chat => chat.id === id)
    if (!chat) return
    currentTurns.current = chat.turns
    setTurns(chat.turns)
    save({ ...old, activeId: id })
  }

  function reset() {
    cancel()
    const old = historyRef.current
    const chat = emptyChat(scenario)
    currentTurns.current = []
    setTurns([])
    save({ version: 1, activeId: chat.id, chats: [chat, ...old.chats.filter(chat => chat.turns.length)] })
  }

  function remove(id: string) {
    if (id === historyRef.current.activeId) cancel()
    const old = historyRef.current
    let chats = old.chats.filter(chat => chat.id !== id)
    if (!chats.length) chats = [emptyChat(scenario)]
    const activeId = id === old.activeId ? chats[0].id : old.activeId
    currentTurns.current = chats.find(chat => chat.id === activeId)!.turns
    setTurns(currentTurns.current)
    save({ version: 1, activeId, chats })
  }

  // Stored answers retain their text; original evidence is fetched and validated again.
  useEffect(() => {
    if (fixtureMode) return
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), 15_000)
    const answers = currentTurns.current.flatMap(turn => turn.answer?.sources.length ? [turn.answer] : [])
    void Promise.allSettled(answers.map(answer => loadAnswerSources(answer, controller.signal)))
      .then(() => { if (!controller.signal.aborted) refreshSources(n => n + 1) })
      .finally(() => clearTimeout(timer))
    return () => { clearTimeout(timer); controller.abort() }
  }, [history.activeId])

  useEffect(() => () => {
    generation.current += 1
    active.current?.abort()
  }, [])

  async function request(query: Query, retry: boolean) {
    if (active.current) return
    const controller = new AbortController()
    const version = ++generation.current
    active.current = controller
    updateTurns(old => retry
      ? old.map(turn => turn.query.request_id === query.request_id
        ? { query, state: 'loading' } : turn)
      : [...old, { query, state: 'loading' }])
    try {
      const answer = await api.current.answer(query, scenario, controller.signal)
      if (controller.signal.aborted || version !== generation.current) return
      if (answer.request_id !== query.request_id) throw new Error('Mismatched request')
      updateTurns(old => old.map(turn => turn.query.request_id === query.request_id
        ? { query, answer, state: 'complete' } : turn))
    } catch {
      if (controller.signal.aborted || version !== generation.current) return
      updateTurns(old => old.map(turn => turn.query.request_id === query.request_id
        ? { query, answer: technicalError(query), state: 'complete' } : turn))
    } finally {
      if (version === generation.current) active.current = null
    }
  }

  function send(question: string, eventDate: string | null = null, documentIds: string[] = []) {
    if (!question.trim() || active.current) return false
    const history: Query['history'] = currentTurns.current.flatMap(turn => turn.state === 'complete'
      && turn.answer && turn.answer.status !== 'technical_error'
      ? [{ role: 'user' as const, content: turn.query.question },
        { role: 'assistant' as const, content: turn.answer.answer_text }]
      : [])
    const query: Query = { request_id: crypto.randomUUID(), question: question.trim(),
      history, event_date: eventDate, document_ids: documentIds }
    while (query.history.length && new TextEncoder().encode(JSON.stringify(query)).length > 100_000) {
      query.history.splice(0, 2)
    }
    void request(query, false)
    return true
  }

  function retry(requestId: string) {
    const last = currentTurns.current.at(-1)
    // A retry belongs to the last failed/cancelled turn of this conversation.
    // Reusing an older snapshot would rewrite history after a later reply.
    if (active.current || !last || last.query.request_id !== requestId
      || (last.state !== 'cancelled' && last.answer?.status !== 'technical_error')) return
    void request(last.query, true)
  }

  return { turns, send, retry, cancel, reset, activate, remove, storageError,
    chats: history.chats, activeId: history.activeId,
    pending: turns.some(turn => turn.state === 'loading') }
}
