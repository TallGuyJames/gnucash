import { ApiError, messageOf } from './api'

/** Put the server's answer next to the field it is about, or at the bottom when no field here matches. */
export function placeError(error: unknown, fields: readonly string[]): { at: (field: string) => string | undefined; rest: string | undefined } {
  const field = error instanceof ApiError && error.field && fields.includes(error.field) ? error.field : null
  return {
    at: (name) => (name === field ? messageOf(error) : undefined),
    rest: error && !field ? `${messageOf(error)}${error instanceof ApiError && error.unconfirmed ? ' If you send it again, it will not be entered twice.' : ''}` : undefined,
  }
}
