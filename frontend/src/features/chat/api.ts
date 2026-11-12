import type { Answer, Query } from '../../shared/contracts'
import { scenarios } from '../../mocks/catalog'
import { apiMode, fixtureMode } from '../../shared/api/config'
import { parseAnswer } from '../../shared/api/answer'
import { CHAT_TIMEOUT_MS, postQuestion, withRequestScope } from '../../shared/api/http'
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

export function createChatApi(options: { timeoutMs?: number } = {}): ChatApi {
  return {
    async answer(query, scenarioName, signal) {
      if (apiMode === 'live') {
        return withRequestScope(signal, options.timeoutMs ?? CHAT_TIMEOUT_MS, async scopedSignal => {
          const answer = await postQuestion(query, scopedSignal)
          await loadAnswerSources(answer, scopedSignal)
          return answer
        })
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
      return parseAnswer({ ...structuredClone(scenario.answer), request_id: query.request_id }, query.request_id)
    },
  }
}
