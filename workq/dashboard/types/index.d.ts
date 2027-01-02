/** One look at workq. `data` asks for its facts as JSON, and is null if this workq cannot do that. */
export type Look = {
  name: string
  help: string
  glance: string[]
  data: string[] | null
  first: boolean
}

/** What a look found. `at` is when those facts are from, and 0 before there are any. */
export type Found = { started: number; at: number; facts: string; text: string; error: string }

declare module 'claude-code' {
  interface PluginState {
    'workq-pane': {
      looks: Shaped<{ looks: Look[]; error: string }>
      found: Shaped<Record<string, Found>>
      current: Shaped<string>
      styles: Shaped<Record<string, string>>
      audience: Shaped<{ chosen: 'all' | 'worker' | ''; usual: 'all' | 'worker' }>
      now: Shaped<number>
    }
  }
}
