import type { Turn } from './useChat'
import type { Query } from '../../shared/contracts'
import { parseAnswer } from '../../shared/api/answer'
import { apiMode } from '../../shared/api/config'

export interface SavedChat {
  id: string
  scenario: string
  turns: Turn[]
}
export interface ChatHistory { version: 1; activeId: string; chats: SavedChat[] }
const key = `psb-chat-history-v1:${apiMode}`
export function emptyChat(scenario: string): SavedChat {
  return { id: crypto.randomUUID(), scenario, turns: [] }
}

function query(value: unknown): Query {
  const q = value as Query
  if (!q || typeof q.request_id !== 'string' || typeof q.question !== 'string'
    || !Array.isArray(q.history) || !q.history.every(m => m && ['user', 'assistant'].includes(m.role) && typeof m.content === 'string')
    || !(q.event_date === null || typeof q.event_date === 'string')
    || !Array.isArray(q.document_ids) || !q.document_ids.every(id => typeof id === 'string')) throw new Error('Invalid query')
  return q
}

export function readHistory(scenario: string): ChatHistory {
  try {
    const raw = localStorage.getItem(key)
    if (raw) {
      const data = JSON.parse(raw) as ChatHistory
      if (data.version !== 1 || !Array.isArray(data.chats)) throw new Error('Invalid history')
      const ids = new Set<string>()
      const chats = data.chats.map(chat => {
        if (!chat || typeof chat.id !== 'string' || ids.has(chat.id) || typeof chat.scenario !== 'string'
          || !Array.isArray(chat.turns)) throw new Error('Invalid chat')
        ids.add(chat.id)
        const requestIds = new Set<string>()
        const turns: Turn[] = chat.turns.map(turn => {
          const q = query(turn.query)
          if (requestIds.has(q.request_id)) throw new Error('Duplicate request')
          requestIds.add(q.request_id)
          if (!['complete', 'loading', 'cancelled'].includes(turn.state)) throw new Error('Invalid state')
          const answer = turn.answer ? parseAnswer(turn.answer, q.request_id) : undefined
          if (turn.state === 'complete' && !answer) throw new Error('Missing answer')
          return { query: q, answer, state: turn.state === 'loading' ? 'cancelled' : turn.state }
        })
        return { id: chat.id, scenario: chat.scenario, turns }
      })
      if (chats.length) return { version: 1, chats, activeId: ids.has(data.activeId) ? data.activeId : chats[0].id }
    }
  } catch { /* Damaged or unavailable storage must not prevent opening the chat. */ }
  const chat = emptyChat(scenario)
  return { version: 1, activeId: chat.id, chats: [chat] }
}

export function writeHistory(history: ChatHistory): boolean {
  try { localStorage.setItem(key, JSON.stringify(history)); return true } catch { return false }
}
