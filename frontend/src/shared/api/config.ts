const configured = import.meta.env.VITE_API_MODE ?? 'fixtures'
export const apiMode = configured === 'fixtures' || configured === 'live' ? configured : 'unconfigured'
export const fixtureMode = apiMode === 'fixtures'
