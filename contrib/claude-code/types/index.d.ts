/** One command of the pane. `line` is its heading, `first` whether it is part of the overview. */
export type Section = { name: string; glance: string[]; line: string; first: boolean }

/** What `/workq` asked for. `error` is not empty if the list of commands could not be read. */
export type View = { all: boolean; sections: Section[]; error: string }

/** What a command printed. `at` is when that look began, `started` when the latest one did. */
export type Look = { started: number; at: number; text: string }

declare module 'claude-code' {
  interface PluginState {
    'workq-pane': {
      view: Shaped<View>
      looks: Shaped<Record<string, Look>>
      choices: Shaped<Record<string, boolean>>
    }
  }
}
