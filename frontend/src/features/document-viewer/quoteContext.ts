import type { Document } from '../../shared/contracts'

export type ContextKind = 'parent' | 'condition' | 'editorial'

export interface ContextSegment {
  kind: ContextKind
  start: number
  end: number
}

export interface DocumentPiece {
  kind: ContextKind | 'selected' | 'plain'
  text: string
}

interface Line { start: number; end: number; text: string }

const EDITORIAL = /^(?:ГАРАНТ:|Информация об изменениях|Действие\s+положений|(?:Стать[яи]|Част[ьи]|Пункт|Подпункт|Абзац)\s.*?(?:изменен|дополнен|утратил|введен|изложен)[а-яё]*(?:\s+силу)?\s+с\s+\d|Федеральн[а-яё]*\s+закон[а-яё]*\s.*(?:внесен|вступающ|изложен|дополнен))/i
const CONDITION = /за исключением|не применя|не распростран|при условии|если иное|кроме случа|в случае, если|не допуска|при соблюдении|независимо от/i
const MAX_CONDITIONS = 4

function lines(characters: string[]): Line[] {
  const result: Line[] = []
  let start = 0
  for (let i = 0; i <= characters.length; i++) {
    if (i === characters.length || characters[i] === '\n') {
      result.push({ start, end: i, text: characters.slice(start, i).join('') })
      start = i + 1
    }
  }
  return result
}

function rank(text: string, law: boolean): number {
  const value = text.trim()
  if (/^Статья\s+\d/.test(value)) return 0
  const clause = /^(\d+(?:\.\d+)*)\.(?:\s|$)/.exec(value)
  if (clause) return law ? 1 : clause[1].split('.').length
  if (/^\d+(?:\.\d+)*\)\s/.test(value)) return 10
  if (/^[а-яёa-z]\)\s/i.test(value)) return 11
  return 12
}

export function isEditorial(text: string): boolean {
  return EDITORIAL.test(text.trim())
}

export function quoteContext(document: Document, quoteStart: number, quoteEnd: number): ContextSegment[] {
  const characters = Array.from(document.text)
  const all = lines(characters)
  const law = document.kind === 'law'
  const segments: ContextSegment[] = []
  for (const line of all) {
    if (line.text.trim() && isEditorial(line.text)) segments.push({ kind: 'editorial', start: line.start, end: line.end })
  }
  const index = all.findIndex(line => line.start <= quoteStart && quoteStart <= line.end)
  if (index < 0) return segments
  const own = rank(all[index].text, law)
  let parent = -1
  for (let i = index - 1; i >= 0; i--) {
    const text = all[i].text
    if (!text.trim() || isEditorial(text)) continue
    const value = rank(text, law)
    if (value === 0) break
    if (value < own) { parent = i; break }
  }
  const boundary = parent >= 0 ? rank(all[parent].text, law) : own
  let end = all.length
  for (let i = index + 1; i < all.length; i++) {
    const text = all[i].text
    if (!text.trim() || isEditorial(text)) continue
    const value = rank(text, law)
    if (value === 0 || (value <= boundary && value < 12)) { end = i; break }
  }
  if (parent >= 0) segments.push({ kind: 'parent', start: all[parent].start, end: all[parent].end })
  let conditions = 0
  for (let i = parent >= 0 ? parent + 1 : index; i < end && conditions < MAX_CONDITIONS; i++) {
    const line = all[i]
    if (line.end > quoteStart && line.start < quoteEnd) continue
    if (!isEditorial(line.text) && CONDITION.test(line.text)) {
      segments.push({ kind: 'condition', start: line.start, end: line.end })
      conditions++
    }
  }
  return segments
}

export function documentPieces(text: string, quoteStart: number, quoteEnd: number,
  segments: ContextSegment[]): DocumentPiece[] {
  const characters = Array.from(text)
  const kinds: (DocumentPiece['kind'])[] = new Array(characters.length).fill('plain')
  const priority: Record<ContextKind, number> = { editorial: 1, condition: 2, parent: 3 }
  const strength = new Array(characters.length).fill(0)
  for (const segment of segments) {
    for (let i = Math.max(0, segment.start); i < Math.min(characters.length, segment.end); i++) {
      if (priority[segment.kind] > strength[i]) { kinds[i] = segment.kind; strength[i] = priority[segment.kind] }
    }
  }
  for (let i = quoteStart; i < quoteEnd; i++) kinds[i] = 'selected'
  const pieces: DocumentPiece[] = []
  for (let i = 0; i < characters.length; i++) {
    const last = pieces[pieces.length - 1]
    if (last && last.kind === kinds[i]) last.text += characters[i]
    else pieces.push({ kind: kinds[i], text: characters[i] })
  }
  return pieces
}
