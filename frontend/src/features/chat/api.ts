import type { Answer, Query } from '../../shared/contracts'
import { scenarios } from '../../mocks/catalog'

export interface ChatApi {
  answer(query: Query, scenario: string, signal: AbortSignal): Promise<Answer>
}

export const fixtureMode = (import.meta.env.VITE_API_MODE ?? 'fixtures') === 'fixtures'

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
