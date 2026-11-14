import type { Answer, Document, Passage } from '../../shared/contracts'
import { resolveSource } from '../sources/resolveSource'

const line = (value: string) => value.split(/\s+/).filter(Boolean).join(' ')

export function canCopy(answer: Answer): boolean {
  return answer.status !== 'technical_error' && (answer.claims.length > 0 || answer.missing_information.length > 0)
}

export function answerForCopy(answer: Answer, documents: Document[], passages: Passage[]): string {
  const numbers = new Map(answer.sources.map((source, index) => [source.passage_id, index + 1]))
  const blocks: string[] = []
  const claims = answer.claims.map(claim => {
    const refs = claim.passage_ids.map(pid => numbers.get(pid)).filter((n): n is number => n !== undefined)
    return line(claim.text) + (refs.length ? ` [${refs.join(', ')}]` : '')
  })
  if (claims.length) blocks.push(claims.join('\n'))
  if (answer.missing_information.length) {
    const heading = answer.status === 'clarification' ? 'Нужно уточнить:' : 'Что пока не установлено:'
    blocks.push([heading, ...answer.missing_information.map(item => '- ' + line(item))].join('\n'))
  }
  if (answer.clarification_question) blocks.push(line(answer.clarification_question))
  if (answer.sources.length) {
    const sources = answer.sources.map((source, index) => {
      const result = resolveSource(source, documents, passages)
      if (result.status !== 'ready') return `[${index + 1}] Источник не найден в базе знаний`
      const edition = result.document.version_label ? line(result.document.version_label) : 'редакция не обозначена'
      const where = result.passage.locator ? line(result.passage.locator) : 'фрагмент документа'
      return `[${index + 1}] ${line(result.document.title)}, ${edition} — ${where}\n«${line(result.selected)}»`
    })
    blocks.push(['Основания:', ...sources].join('\n'))
  }
  return blocks.join('\n\n')
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return false
  }
}
