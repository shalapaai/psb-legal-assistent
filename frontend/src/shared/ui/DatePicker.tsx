import { useCallback, useEffect, useRef, useState } from 'react'
import { useDismiss } from './useDismiss'
import './controls.css'

const MIN_YEAR = 2000
const MAX_YEAR = 2099
const WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const months = Array.from({ length: 12 }, (_, month) => {
  const name = new Intl.DateTimeFormat('ru-RU', { month: 'long', timeZone: 'UTC' }).format(new Date(Date.UTC(2000, month, 1)))
  return name.charAt(0).toUpperCase() + name.slice(1)
})

const dayMonth = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', timeZone: 'UTC' })
const spoken = (year: number, month: number, day: number) => `${dayMonth.format(new Date(Date.UTC(year, month, day)))} ${year}`

const pad = (n: number) => String(n).padStart(2, '0')
const toIso = (year: number, month: number, day: number) => `${year}-${pad(month + 1)}-${pad(day)}`

function fromIso(value: string) {
  const [year, month, day] = value.split('-').map(Number)
  return { year, month: month - 1, day }
}

function inRange(date: Date) {
  return date.getUTCFullYear() >= MIN_YEAR && date.getUTCFullYear() <= MAX_YEAR
}

function shifted(value: string, days: number, monthsToAdd = 0): string | null {
  const { year, month, day } = fromIso(value)
  const lastDay = new Date(Date.UTC(year, month + monthsToAdd + 1, 0)).getUTCDate()
  const date = monthsToAdd
    ? new Date(Date.UTC(year, month + monthsToAdd, Math.min(day, lastDay)))
    : new Date(Date.UTC(year, month, day + days))
  return inRange(date) ? toIso(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate()) : null
}

export function formatRu(value: string): string {
  const { year, month, day } = fromIso(value)
  return `${pad(day)}.${pad(month + 1)}.${year}`
}

export function parseRu(text: string): string | null {
  const match = /^(\d{2})\.?(\d{2})\.?(\d{4})$/.exec(text.trim())
  if (!match) return null
  const [day, month, year] = [Number(match[1]), Number(match[2]) - 1, Number(match[3])]
  const date = new Date(Date.UTC(year, month, day))
  if (date.getUTCDate() !== day || date.getUTCMonth() !== month || !inRange(date)) return null
  return toIso(year, month, day)
}

function today(): string {
  const now = new Date()
  return toIso(Math.min(MAX_YEAR, Math.max(MIN_YEAR, now.getFullYear())), now.getMonth(), now.getDate())
}

export function DatePicker({ value, onChange, inputId }: {
  value: string
  onChange: (iso: string) => void
  inputId: string
}) {
  const [text, setText] = useState(value ? formatRu(value) : '')
  const [open, setOpen] = useState(false)
  const [mode, setMode] = useState<'days' | 'months'>('days')
  const [view, setView] = useState(() => fromIso(value || today()))
  const [focus, setFocus] = useState(value || today())
  const root = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const grid = useRef<HTMLDivElement>(null)
  const refocus = useRef(false)
  const close = useCallback(() => setOpen(false), [])
  useDismiss(root, open, close)

  useEffect(() => {
    if (value !== (parseRu(text) ?? '')) setText(value ? formatRu(value) : '')
  }, [value])

  useEffect(() => {
    if (!open || !refocus.current) return
    refocus.current = false
    grid.current?.querySelector<HTMLElement>(`[data-day="${focus}"]`)?.focus()
  }, [open, focus, view, mode])

  function show() {
    const start = value || today()
    setView(fromIso(start)); setFocus(start); setMode('days')
    refocus.current = true
    setOpen(true)
  }

  function choose(iso: string) {
    onChange(iso)
    setOpen(false)
    input.current?.focus()
  }

  function step(monthsToAdd: number) {
    const date = new Date(Date.UTC(view.year, view.month + monthsToAdd, 1))
    if (!inRange(date)) return
    setView({ year: date.getUTCFullYear(), month: date.getUTCMonth(), day: 1 })
  }

  function moveFocus(next: string | null) {
    if (!next) return
    const { year, month } = fromIso(next)
    setView({ year, month, day: 1 })
    setFocus(next)
    refocus.current = true
  }

  function gridKey(event: React.KeyboardEvent) {
    const steps: Record<string, () => string | null> = {
      ArrowLeft: () => shifted(focus, -1), ArrowRight: () => shifted(focus, 1),
      ArrowUp: () => shifted(focus, -7), ArrowDown: () => shifted(focus, 7),
      PageUp: () => shifted(focus, 0, -1), PageDown: () => shifted(focus, 0, 1),
    }
    if (event.key in steps) { event.preventDefault(); moveFocus(steps[event.key]()) }
  }

  const first = (new Date(Date.UTC(view.year, view.month, 1)).getUTCDay() + 6) % 7
  const length = new Date(Date.UTC(view.year, view.month + 1, 0)).getUTCDate()
  const cells = [...Array<null>(first).fill(null), ...Array.from({ length }, (_, i) => i + 1)]
  const now = today()

  return <div className="picker date-picker" ref={root}>
    <div className="date-field">
      <input ref={input} id={inputId} type="text" inputMode="numeric" autoComplete="off" placeholder="дд.мм.гггг" maxLength={10}
        value={text} aria-invalid={text !== '' && parseRu(text) === null ? true : undefined}
        onChange={event => {
          const next = event.target.value.replace(/[^\d.]/g, '')
          setText(next)
          if (next === '') onChange('')
          else { const parsed = parseRu(next); if (parsed) onChange(parsed) }
        }}
        onBlur={() => { if (parseRu(text) === null && text !== '') { setText(value ? formatRu(value) : ''); } }} />
      <button type="button" className="date-open" aria-label="Открыть календарь" aria-expanded={open}
        onClick={() => open ? close() : show()}>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <rect x="3.5" y="5" width="17" height="15.5" rx="2.5" /><path d="M3.5 10h17M8 3v4M16 3v4" /></svg>
      </button>
    </div>
    {open && <div className="picker-popover date-popover" role="dialog" aria-label="Выбор даты"
      onKeyDown={event => { if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); setOpen(false); input.current?.focus() } }}>
      <div className="date-head">
        {mode === 'days'
          ? <button type="button" className="date-title" aria-live="polite" onClick={() => setMode('months')}>{months[view.month]} {view.year}</button>
          : <span className="date-title is-static">{view.year}</span>}
        <div className="date-nav">
          <button type="button" aria-label={mode === 'days' ? 'Предыдущий месяц' : 'Предыдущий год'}
            disabled={mode === 'days' ? view.year === MIN_YEAR && view.month === 0 : view.year === MIN_YEAR}
            onClick={() => mode === 'days' ? step(-1) : setView({ ...view, year: view.year - 1 })}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><polyline points="15 6 9 12 15 18" /></svg></button>
          <button type="button" aria-label={mode === 'days' ? 'Следующий месяц' : 'Следующий год'}
            disabled={mode === 'days' ? view.year === MAX_YEAR && view.month === 11 : view.year === MAX_YEAR}
            onClick={() => mode === 'days' ? step(1) : setView({ ...view, year: view.year + 1 })}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><polyline points="9 6 15 12 9 18" /></svg></button>
        </div>
      </div>
      {mode === 'months'
        ? <div className="date-months" role="group" aria-label="Месяц">
          {months.map((name, month) => <button key={name} type="button" className={month === view.month ? 'is-selected' : undefined}
            onClick={() => { setView({ ...view, month }); setFocus(toIso(view.year, month, 1)); refocus.current = true; setMode('days') }}>{name}</button>)}
        </div>
        : <div ref={grid} className="date-grid" role="grid" aria-label={`${months[view.month]} ${view.year}`} onKeyDown={gridKey}>
          {WEEKDAYS.map(day => <span key={day} className="date-weekday" role="columnheader">{day}</span>)}
          {cells.map((day, position) => {
            if (day === null) return <span key={`blank-${position}`} role="gridcell" />
            const iso = toIso(view.year, view.month, day)
            const classes = [iso === value ? 'is-selected' : '', iso === now ? 'is-today' : ''].filter(Boolean).join(' ')
            return <button key={iso} type="button" role="gridcell" data-day={iso} className={classes || undefined}
              tabIndex={iso === focus ? 0 : -1} aria-selected={iso === value} aria-current={iso === now ? 'date' : undefined}
              aria-label={spoken(view.year, view.month, day)}
              onClick={() => choose(iso)}>{day}</button>
          })}
        </div>}
      <div className="date-foot">
        <button type="button" className="text-action" onClick={() => choose(now)}>Сегодня</button>
        <button type="button" className="text-action" disabled={!value} onClick={() => choose('')}>Сбросить</button>
      </div>
    </div>}
  </div>
}
