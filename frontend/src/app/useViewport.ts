import { useEffect, useRef } from 'react'

/** Keep controls inside the visible viewport when a phone keyboard pans/shrinks it. */
export function useViewport() {
  const shell = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = shell.current!, viewport = window.visualViewport
    const update = () => {
      // A pinch zoom must retain the normal layout and allow browser panning.
      const unzoomed = !viewport || Math.abs(viewport.scale - 1) < 0.01
      const height = unzoomed && viewport ? Math.min(viewport.height, innerHeight) : innerHeight
      element.style.setProperty('--viewport-height', `${height}px`)
      element.style.setProperty('--viewport-top', `${unzoomed ? viewport?.offsetTop ?? 0 : 0}px`)
      element.toggleAttribute('data-compact-height', height < 500)
    }
    update()
    viewport?.addEventListener('resize', update)
    viewport?.addEventListener('scroll', update)
    window.addEventListener('resize', update)
    return () => {
      viewport?.removeEventListener('resize', update)
      viewport?.removeEventListener('scroll', update)
      window.removeEventListener('resize', update)
    }
  }, [])
  return shell
}
