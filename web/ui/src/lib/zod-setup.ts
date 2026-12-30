import { z } from 'zod'

// Zod speeds itself up by building functions from text. The content security policy blocks that
// and logs each attempt, so it is off. Imported before any screen.
z.config({ jitless: true })
