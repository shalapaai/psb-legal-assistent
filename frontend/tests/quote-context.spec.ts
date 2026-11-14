import { expect, test } from '@playwright/test'
import type { Document } from '../src/shared/contracts'
import { documentPieces, quoteContext } from '../src/features/document-viewer/quoteContext'

const article = [
  'Статья 164. Налоговые ставки',
  '',
  'Пункт 1 изменен с 1 января 2026 г. - Федеральный закон от 1 мая 2025 г. N 1-ФЗ',
  '',
  '1. Налогообложение производится по налоговой ставке 0 процентов при реализации:',
  '',
  '1) товаров, вывезенных в таможенной процедуре экспорта;',
  '',
  '5) товаров (работ, услуг) в области космической деятельности.',
  '',
  'Положения настоящего подпункта не применяются к услугам связи.',
  '',
  '2. Налогообложение производится по налоговой ставке 10 процентов при реализации:',
  '',
  '1) продовольственных товаров, за исключением деликатесной продукции;',
].join('\n')

const law: Document = {
  document_id: 'law-164', title: 'Статья 164', source_name: 'законы__НК_ст164.txt', text: article,
  kind: 'law', version_label: null, valid_from: null, valid_to: null, signed_at: null,
  snapshot_date: '2026-10-10', applicability: null,
}

function locate(text: string, quote: string) {
  const start = Array.from(text.slice(0, text.indexOf(quote))).length
  return [start, start + Array.from(quote).length] as const
}

function textOf(kind: string, start: number, end: number, document = law) {
  return quoteContext(document, start, end).filter(s => s.kind === kind)
    .map(s => Array.from(document.text).slice(s.start, s.end).join(''))
}

test('long article shows the parent clause and the exception of the same clause', () => {
  const [start, end] = locate(article, '5) товаров (работ, услуг) в области космической деятельности.')
  expect(textOf('parent', start, end)).toEqual(['1. Налогообложение производится по налоговой ставке 0 процентов при реализации:'])
  expect(textOf('condition', start, end)).toEqual(['Положения настоящего подпункта не применяются к услугам связи.'])
})

test('an exception of another clause is not attached to the quote', () => {
  const [start, end] = locate(article, '5) товаров (работ, услуг) в области космической деятельности.')
  expect(textOf('condition', start, end).join(' ')).not.toContain('деликатесной')
  const [second, secondEnd] = locate(article, '1) продовольственных товаров, за исключением деликатесной продукции;')
  expect(textOf('parent', second, secondEnd)).toEqual(['2. Налогообложение производится по налоговой ставке 10 процентов при реализации:'])
  expect(textOf('condition', second, secondEnd)).toEqual([])
})

test('editorial notes are marked apart from the norm', () => {
  const [start, end] = locate(article, '1) товаров, вывезенных в таможенной процедуре экспорта;')
  expect(textOf('editorial', start, end)).toEqual(['Пункт 1 изменен с 1 января 2026 г. - Федеральный закон от 1 мая 2025 г. N 1-ФЗ'])
  expect(textOf('parent', start, end)).toEqual(['1. Налогообложение производится по налоговой ставке 0 процентов при реализации:'])
})

test('company clauses use dotted numbering for the parent', () => {
  const text = '3. Арендная плата\n3.1. Плата 450 000 рублей.\n3.2. Вносится до 5-го числа.\n4. Права сторон'
  const lease = { ...law, kind: 'company' as const, text }
  const [start, end] = locate(text, '3.2. Вносится до 5-го числа.')
  expect(textOf('parent', start, end, lease)).toEqual(['3. Арендная плата'])
})

test('pieces reproduce the original text exactly, including astral characters', () => {
  const text = 'Статья 1.\n1. Пункт 🙂 текст\nза исключением случаев 🙂.\n'
  const document = { ...law, text }
  const [start, end] = locate(text, '1. Пункт 🙂 текст')
  const pieces = documentPieces(text, start, end, quoteContext(document, start, end))
  expect(pieces.map(p => p.text).join('')).toBe(text)
  expect(pieces.filter(p => p.kind === 'selected').map(p => p.text)).toEqual(['1. Пункт 🙂 текст'])
})
