import type { Answer, AnswerStatus } from '../../shared/contracts'

export const statusLabels: Record<AnswerStatus, string> = {
  answered: 'Ответ по документам',
  partial: 'Подтверждена часть ответа',
  clarification: 'Нужно уточнение',
  insufficient_evidence: 'Недостаточно документов',
  refused_illegal: 'Запрос требует правомерной постановки',
  out_of_scope: 'Вопрос вне юридической роли',
  technical_error: 'Не удалось получить ответ',
}

/** Presentation only: never infer a legal answer or add unavailable documents. */
export function followUp(answer: Answer) {
  switch (answer.status) {
    case 'clarification':
      return {
        title: 'Продолжим этот вопрос',
        hint: 'Ответьте на уточняющий вопрос в поле ниже. Предыдущие реплики сохранятся.',
        label: 'Уточнить обстоятельства',
        placeholder: 'Введите ответ на уточняющий вопрос…',
      }
    case 'partial':
      return {
        title: 'Как дополнить ответ',
        hint: answer.clarification_question
          ? 'Ответьте на уточняющий вопрос ниже. Подтверждённая часть ответа и её основания останутся в диалоге.'
          : 'Уточните недостающие обстоятельства или задайте вопрос по подтверждённой части. Ответ возможен только по документам базы.',
        label: 'Уточнить обстоятельства',
        placeholder: 'Уточните обстоятельства или задайте следующий вопрос…',
      }
    default:
      return null
  }
}
