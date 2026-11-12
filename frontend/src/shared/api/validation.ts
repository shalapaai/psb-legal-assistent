export function invalid(): never { throw new Error('Данные сервиса не соответствуют контракту v0.2.') }
export function record(value: unknown, fields: string[]): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return invalid()
  const object = value as Record<string, unknown>
  if (Object.keys(object).length !== fields.length || fields.some(key => !Object.prototype.hasOwnProperty.call(object, key))) return invalid()
  return object
}
export function text(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()
    || Array.from(value).some(char => { const point = char.codePointAt(0)!; return point >= 0xd800 && point <= 0xdfff })) return invalid()
  return value
}
export function strings(value: unknown): string[] {
  if (!Array.isArray(value)) return invalid()
  const result = value.map(text)
  if (new Set(result).size !== result.length) return invalid()
  return result
}
export function optionalText(value: unknown): string | null { return value === null ? null : text(value) }
