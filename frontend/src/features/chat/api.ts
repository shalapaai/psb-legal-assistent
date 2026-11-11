import type { Answer, Query } from '../../shared/contracts'
import { scenarios } from '../../mocks/catalog'
import { apiMode, fixtureMode } from '../../shared/api/config'
import { loadAnswerSources } from '../../shared/api/sources'

export { fixtureMode } from '../../shared/api/config'

export interface ChatApi {
  answer(query: Query, scenario: string, signal: AbortSignal): Promise<Answer>
}

export function technicalError(query: Query): Answer {
  return {
    request_id: query.request_id, status: 'technical_error',
    answer_text: 'Не удалось получить ответ. Повторите запрос позже.',
    reason: 'Сервис ответа недоступен. Ваш вопрос сохранён в диалоге.',
    claims: [], sources: [], missing_information: [], clarification_question: null,
  }
}

export function createChatApi(): ChatApi {
  return {
    async answer(query, scenarioName, signal) {
      if (apiMode === 'live') {
        const response = await fetch('/api/questions', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(query), signal,
        })
        if (!response.ok) throw new Error('Answer service unavailable')
        const answer = await response.json() as Answer
        const statuses = ['answered', 'partial', 'clarification', 'insufficient_evidence',
          'refused_illegal', 'out_of_scope', 'technical_error']
        if (answer.request_id !== query.request_id || !statuses.includes(answer.status)
          || typeof answer.answer_text !== 'string' || !answer.answer_text.trim()
          || !Array.isArray(answer.claims) || !Array.isArray(answer.sources)
          || !Array.isArray(answer.missing_information)) throw new Error('Invalid answer')
        if (Array.from(answer.answer_text).length > 10_000
          || answer.missing_information.some(item => typeof item !== 'string')
          || !(answer.reason === null || typeof answer.reason === 'string')
          || !(answer.clarification_question === null || typeof answer.clarification_question === 'string')
          || answer.sources.some(source => typeof source.document_id !== 'string'
            || typeof source.passage_id !== 'string' || typeof source.quote !== 'string')
          || answer.claims.some(claim => typeof claim.text !== 'string' || !Array.isArray(claim.passage_ids)
            || claim.passage_ids.some(pid => !answer.sources.some(source => source.passage_id === pid)))) {
          throw new Error('Invalid answer fields')
        }
        await loadAnswerSources(answer, signal)
        return answer
      }
      if (!fixtureMode) throw new Error('Live API is not configured')
      const scenario = scenarios.find(item => item.name === scenarioName)
      if (!scenario) throw new Error('Unknown fixture scenario')
      await new Promise<void>((resolve, reject) => {
        const abort = () => {
          clearTimeout(timer)
          reject(new DOMException('Aborted', 'AbortError'))
        }
        const timer = setTimeout(() => {
          signal.removeEventListener('abort', abort)
          resolve()
        }, 650)
        if (signal.aborted) abort()
        else signal.addEventListener('abort', abort, { once: true })
      })
      return { ...structuredClone(scenario.answer), request_id: query.request_id }
    },
  }
}
