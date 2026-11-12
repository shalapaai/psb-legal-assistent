import type { Answer } from '../contracts'
import { catalog } from '../../mocks/catalog'
import { fixtureMode } from './config'
import { SourceRepository } from './source-repository'

const live = new SourceRepository()

export function sourceCatalog() {
  return fixtureMode ? catalog : live.snapshot()
}

export async function loadAnswerSources(answer: Answer, signal: AbortSignal) {
  await live.load(answer, signal)
}
