import type { Locator } from '@playwright/test'

/** Keyboard scrolling animates beyond the first frame that exposes the text. */
export async function settleScroll(locator: Locator): Promise<void> {
  await locator.evaluate(element => new Promise<void>((resolve, reject) => {
    const deadline = performance.now() + 5000
    let previous = '', stable = 0
    const frame = () => {
      const position = `${element.scrollTop}:${element.clientHeight}:${element.scrollHeight}`
      stable = position === previous ? stable + 1 : 0
      previous = position
      if (stable >= 5) { resolve(); return }
      if (performance.now() >= deadline) { reject(new Error('Document scrolling did not settle')); return }
      requestAnimationFrame(frame)
    }
    requestAnimationFrame(frame)
  }))
}
