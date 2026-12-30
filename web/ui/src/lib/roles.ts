import { useMe } from './queries'
import type { Role } from './types'

const RANK: Record<Role, number> = { viewer: 0, editor: 1, admin: 2 }

export const atLeast = (role: Role | undefined, needed: Role): boolean => role !== undefined && RANK[role] >= RANK[needed]

/** Hides what somebody cannot do. The server decides; this only avoids dead buttons. */
export const useCan = (needed: Role): boolean => atLeast(useMe().data?.role, needed)
