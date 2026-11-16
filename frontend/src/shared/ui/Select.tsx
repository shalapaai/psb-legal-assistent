import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { useDismiss } from './useDismiss'
import './controls.css'

export interface SelectOption { value: string; label: string }
export interface SelectGroup { label?: string; options: SelectOption[] }

export function Select({ value, onChange, groups, labelledBy }: {
  value: string
  onChange: (value: string) => void
  groups: SelectGroup[]
  labelledBy: string
}) {
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const list = useRef<HTMLDivElement>(null)
  const id = useId()
  const options = useMemo(() => groups.flatMap(group => group.options), [groups])
  const selected = options.find(option => option.value === value)
  const close = useCallback(() => setOpen(false), [])
  useDismiss(root, open, close)

  useEffect(() => {
    if (!open) return
    list.current?.focus({ preventScroll: true })
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [open])

  useEffect(() => {
    if (open) list.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [open, active])

  function show() {
    setActive(Math.max(0, options.findIndex(option => option.value === value)))
    setOpen(true)
  }

  function pick(index: number) {
    const option = options[index]
    if (option) onChange(option.value)
    setOpen(false)
    trigger.current?.focus()
  }

  function key(event: React.KeyboardEvent) {
    const last = options.length - 1
    const moves: Record<string, number> = {
      ArrowDown: Math.min(last, active + 1), ArrowUp: Math.max(0, active - 1), Home: 0, End: last,
    }
    if (event.key in moves) { event.preventDefault(); setActive(moves[event.key]) }
    else if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); pick(active) }
    else if (event.key === 'Escape') { event.preventDefault(); setOpen(false); trigger.current?.focus() }
    else if (event.key === 'Tab') setOpen(false)
  }

  let index = -1
  return <div className="picker" ref={root}>
    <button ref={trigger} type="button" className="picker-trigger" aria-haspopup="listbox" aria-expanded={open}
      aria-labelledby={labelledBy} aria-controls={open ? id : undefined}
      onClick={() => open ? close() : show()}
      onKeyDown={event => { if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); show() } }}>
      <span className="picker-value">{selected?.label ?? ''}</span>
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9" /></svg>
    </button>
    {open && <div ref={list} id={id} className="picker-popover picker-list" role="listbox" tabIndex={-1}
      aria-labelledby={labelledBy} aria-activedescendant={`${id}-${active}`} onKeyDown={key}>
      {groups.map((group, position) => <div key={group.label ?? position} role="group" aria-label={group.label} className="picker-group">
        {group.label && <div className="picker-group-label" aria-hidden="true">{group.label}</div>}
        {group.options.map(option => {
          index += 1
          const current = index
          return <div key={option.value} id={`${id}-${current}`} data-index={current} role="option"
            aria-selected={option.value === value} className={`picker-option ${current === active ? 'is-active' : ''}`}
            onPointerMove={() => setActive(current)} onClick={() => pick(current)}>{option.label}</div>
        })}
      </div>)}
    </div>}
  </div>
}
