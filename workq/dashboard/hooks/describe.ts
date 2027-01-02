// Reads the descriptions in looks.ts: what they say about given facts, and which fields they read.
import type { Described, Each, Part, Text } from './looks'

export const many = (count: number, one: string, more = `${one}s`) => `${count} ${count === 1 ? one : more}`
export const list = (value: any): any[] => Array.isArray(value) ? value : []
export const line = (value: any) => String(value ?? '').replace(/\s+/g, ' ').trim()
/** A task's text without what follows its first sentence or two: why, needs and steps. */
export const title = (text: any) => line(text).split(/ (?:Why|Needs|Done when|Not part of this|Workq|Takeover):/)[0]!
export const day = (time: any) => line(time).slice(0, 16).replace('T', ' ')

export function span(milliseconds: number): string {
  const minutes = Math.max(0, Math.floor(milliseconds / 60_000))
  if (minutes < 1) return 'now'
  if (minutes < 60) return `${minutes}m`
  const hours = Math.floor(minutes / 60)
  return hours < 48 ? `${hours}h ${minutes % 60}m` : `${Math.floor(hours / 24)}d`
}

/** Whether the list of commands says who each is for. An older workq does not. */
export const saysWho = (facts: any) => list(facts?.commands).some(one => typeof one?.lead_only === 'boolean')

/** The list of commands without what only leads may use. A command that is theirs in part stays. */
export function forWorker(facts: any): any {
  const open = (all: any) => list(all).filter(one => !one?.lead_only)
  const without = (node: any) => ({
    ...node, lead_note: null, actions: open(node.actions).map(without), options: open(node.options), arguments: open(node.arguments),
  })
  return { ...facts, commands: open(facts.commands).map(without) }
}

/** The list of commands as it is shown: each action under its command, and what is for leads in words. */
export function listing(facts: any): any {
  if (!Array.isArray(facts.commands)) throw new Error('odd facts at commands')
  const row = (node: any, name: string) => ({
    name, help: node.help, open: name,
    leads: node.lead_only ? 'for leads' : node.lead_note ? `for leads: ${node.lead_note}` : '',
  })
  return { version: facts.version, commands: facts.commands.flatMap((command: any) => [row(command, command.name),
    ...list(command.actions).map(action => row(action, `${command.name} ${action.name}`))]) }
}

const FORMATS: Record<string, (value: any, at: number) => string> = {
  title, day,
  date: value => day(value).slice(0, 10),
  time: value => day(value).slice(11),
  ago: (value, at) => value ? span(at - Date.parse(value)) : '',
  seconds: value => value == null ? '' : span(value * 1000),
  count: value => String(list(value).length),
  tasks: value => many(Number(value ?? 0), 'task'),
  /** What somebody did or does, in words. That something changed says too little. */
  act: value => value === 'changed' ? '' : line(value).replace(/-/g, ' '),
  sprint: value => line(value).replace(/^sprint\//, ''),
  proposal: value => line(value).replace(/^\[workq-proposal \w+\] /, ''),
}

/** What a text is about: all the facts, one record of them, and the record's name if it has one. */
export type Scope = { facts: any; record: any; name: string }

export function valueAt(path: string, { facts, record, name }: Scope): any {
  if (path === '*') return name
  return path.replace(/^\^/, '').split(/[.[\]]+/).filter(Boolean)
    .reduce((value, step) => value?.[step === '*' ? name : step], path.startsWith('^') ? facts : record)
}

const FIELD = /\{([^{}?!=:]+)(?:(\?|!=|!|=)([^{}:]*))?(?::(\w+))?\}/g

const hasNothing = (value: any) => !value || (Array.isArray(value) && !value.length)

/** What the text says, or nothing if it is left out. */
export function textOf(text: Text | undefined, scope: Scope, at: number): string {
  if (Array.isArray(text)) {
    for (const one of text) {
      const said = textOf(one, scope, at)
      if (said) return said
    }
    return ''
  }
  let isWhole = true
  const said = (text ?? '').replace(FIELD, (_, path, test, wanted, format) => {
    const value = valueAt(path, scope)
    if (test) {
      const holds = test === '?' ? !hasNothing(value) : test === '!' ? hasNothing(value)
        : (String(value) === wanted) === (test === '=')
      isWhole &&= holds
      return ''
    }
    const plain = list(value).length ? value.join(', ') : value === true ? 'yes' : value === false ? 'no' : value
    if (!format && plain && typeof plain === 'object' && !Array.isArray(plain)) throw new Error(`${path} is not a text`)
    const shown = line(format ? FORMATS[format]!(value, at) : plain)
    isWhole &&= shown !== ''
    return shown
  })
  return isWhole ? line(said) : ''
}

/** The records at `from`, each with its name if it has one. */
function recordsAt(from: string | undefined, scope: Scope): Scope[] {
  if (!from) return [scope]
  const value = valueAt(from.replace(/\[]$|\.\*$/, ''), scope)
  if (value == null) return []
  if (from.endsWith('[]') !== Array.isArray(value) || typeof value !== 'object') throw new Error(`odd facts at ${from}`)
  if (from.endsWith('.*')) return Object.entries(value).map(([name, record]) => ({ ...scope, record, name }))
  return (from.endsWith('[]') ? value : [value]).map((record: any) => ({ ...scope, record }))
}

/** `isList` is true for a detail that is made from a list. */
export type Detail = { name: string; texts: string[]; isList: boolean }
export type Item = {
  title: string; state: string; value: string; of: string; command: string; open: string
  details: Detail[]; aside: Detail[]
}

const isEach = (text: Text | Each): text is Each => typeof text === 'object' && !Array.isArray(text)

export function itemsOf(part: Part, scope: Scope, at: number): Item[] {
  return recordsAt(part.from, scope).map(one => {
    const say = (text?: Text) => textOf(text, one, at)
    const details = (all: Record<string, Text | Each> = {}): Detail[] => Object.entries(all).map(([name, text]) => ({
      name, isList: isEach(text), texts: (isEach(text)
        ? recordsAt(text.each, one).map(inner => textOf(text.says, inner, at)) : [say(text)]).filter(Boolean),
    }))
    const item = {
      title: say(part.title), state: say(part.state), value: say(part.value), of: say(part.of),
      command: say(part.command), open: say(part.open), details: details(part.details), aside: details(part.aside),
    }
    // Leaving out one of many would hide it, so the facts are then drawn plainly.
    if (!item.title && part.from?.endsWith('[]')) throw new Error(`a record of ${part.from} has no title`)
    return item
  }).filter(item => item.title)
}

export const TASK_STATES = ['available', 'awaiting review', 'blocked', 'claimed', 'finished', 'paused', 'waiting']

/**
 * Every field that a description reads, and each that it is in, as in `tasks[].claim.pr`. Where users
 * choose the name of a record, as for a chat, it is `main` here.
 */
export function fieldsOf(look: Described): string[] {
  const found = new Set<string>()
  const add = (path: string, base = '') => {
    const steps = (path.startsWith('^') ? path.slice(1) : `${base}${path}`).replace(/\[\d+]/g, '[]').replace(/\*/g, 'main').split('.')
    steps.forEach((_, to) => found.add(steps.slice(0, to + 1).join('.').replace(/\[]$/, '')))
  }
  const read = (text: Text | Each | undefined, base: string): void => {
    if (!text) return
    if (isEach(text)) {
      add(text.each, base)
      return read(text.says, `${base}${text.each}.`)
    }
    for (const [, path] of [text].flat().join(' ').matchAll(FIELD)) if (path !== '*') add(path!, base)
  }
  for (const path of look.warn ?? []) add(path)
  for (const part of look.parts ?? [look]) {
    if (part.each) add(part.each)
    const outer = part.each ? `${part.each}.` : ''
    for (const text of [part.name, part.empty]) read(text, outer)
    if (part.counts) for (const state of TASK_STATES) add(`${part.counts}.${state}`, outer)
    if (part.from) add(part.from, outer)
    const inner = part.from ? `${outer}${part.from}.` : outer
    for (const text of [part.title, part.state, part.value, part.of, part.command, part.open,
      ...Object.values(part.details ?? {}), ...Object.values(part.aside ?? {})]) read(text, inner)
  }
  return [...found].sort()
}
