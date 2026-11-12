import type { Answer, Query } from '../contracts'
import { parseAnswer } from './answer'

export const CHAT_TIMEOUT_MS = 210_000

/** One cancellation/deadline scope includes generation and source downloads. */
export async function withRequestScope<T>(signal: AbortSignal, timeoutMs: number,
  operation: (signal: AbortSignal) => Promise<T>): Promise<T> {
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) throw new Error('Некорректное время ожидания.')
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
  const controller = new AbortController()
  const cancel = () => controller.abort()
  signal.addEventListener('abort', cancel, { once: true })
  const timer = setTimeout(cancel, timeoutMs)
  try { return await operation(controller.signal) }
  finally { clearTimeout(timer); signal.removeEventListener('abort', cancel) }
}

/** Never expose HTTP error bodies or accept a model draft as an Answer. */
export async function postQuestion(query: Query, signal: AbortSignal): Promise<Answer> {
  const response = await fetch('/api/questions', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(query), signal,
  })
  let payload: unknown
  try { payload = await response.json() }
  catch { throw new Error('Сервис вернул некорректный ответ.') }
  const answer = parseAnswer(payload, query.request_id)
  if (!response.ok && answer.status !== 'technical_error') throw new Error('Сервис ответа недоступен.')
  return answer
}
