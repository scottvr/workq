// How the facts of each look are drawn. A view gets plain data and changes nothing. Each look but the
// overview is described in looks.ts, and drawn by one of the archetypes here. A look without a
// description is drawn by `anything`, so that a new command of workq needs no change, and so is each
// other look when the person switches it to plain. tests/fields.ts has every field that is read, and
// a test of workq fails if workq no longer gives it.
import { day, itemsOf, line, list, listing, many, span, textOf, title, valueAt } from './describe'
import type { Detail, Item, Scope } from './describe'
import { LOOKS } from './looks'
import type { Archetype, Described, Part } from './looks'

export type Draw = {
  ui: any
  columns: number
  /** When the facts are from, in milliseconds. */
  at: number
  /** Show another look, if this workq has it. */
  go: (name: string) => (() => void) | undefined
  /** The look that is being drawn. */
  here?: string
}

/** Each state has one mark and color everywhere. A board has its groups in this order. */
const MARKS: Record<string, [string, string | undefined]> = {
  'awaiting review': ['◆', 'warning'], claimed: ['▶', 'claude'], available: ['○', 'suggestion'],
  waiting: ['…', 'inactive'], paused: ['‖', 'inactive'], blocked: ['✕', 'error'], finished: ['✔', 'success'],
  'at work': ['▶', 'claude'], idle: ['○', 'inactive'], held: ['◆', 'warning'], closing: ['◌', 'warning'],
  'runs agent': ['▶', 'claude'], 'waits for limit': ['…', 'inactive'], 'waits for task': ['…', 'inactive'],
  failed: ['✕', 'error'], skipped: ['·', 'inactive'], ok: ['✔', 'success'],
  yes: ['✔', 'success'], no: ['○', 'inactive'],
}

/** The most rows that a long list shows. */
const MOST = 40

const HIDDEN = /[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]/g

/** Parsed JSON has the real characters again, so write out those that could fool a reader. */
export function clean(value: any): any {
  if (typeof value === 'string') {
    return value.replace(/\r\n/g, '\n').replace(HIDDEN, one => one === '\n' ? '\n'
      : `\\u${one.charCodeAt(0).toString(16).padStart(4, '0')}`)
  }
  if (Array.isArray(value)) return value.map(clean)
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([key, one]) => [clean(key), clean(one)]))
  }
  return value
}

const since = (draw: Draw, time: any) => time ? span(draw.at - Date.parse(time)) : ''

function Line({ ui, columns }: Draw, parts: any[], key?: string) {
  const { Box } = ui
  return <Box key={key} flexDirection="row" gap={1} width={columns}>{parts.filter(Boolean)}</Box>
}

function words({ ui }: Draw, text: any, style: any = {}) {
  const { Box, Text } = ui
  const { width, right, ...rest } = style
  const shown = right ? line(text).padStart(width) : line(text)
  const drawn = <Text wrap="truncate-end" maxLines={1} {...rest}>{shown || ' '}</Text>
  return width ? <Box width={width} flexShrink={0}>{drawn}</Box>
    : <Box flexShrink={1} flexGrow={1} minWidth={0}>{drawn}</Box>
}

const fixed = (draw: Draw, text: any, style: any = {}) =>
  words(draw, text, { width: Math.max(1, line(text).length), ...style })

function part(draw: Draw, name: string, count: number | null, rows: any[], empty = 'nothing', to?: string) {
  const { Box, Button, Text } = draw.ui
  const open = to ? draw.go(to) : undefined
  return (
    <Box flexDirection="column" marginBottom={1}>
      {(name || !rows.length) && <Box flexDirection="row" gap={1}>
        {name && <Text weight="bold">{name}</Text>}
        {count ? <Text color="claude">{String(count)}</Text> : null}
        {!rows.length && <Text dimColor>{empty}</Text>}
        {open && <Button key={`open ${to} from ${name}`} plain dimColor onPress={open}>{`${to} ›`}</Button>}
      </Box>}
      {rows}
    </Box>
  )
}

/** What happened, as in `submitted PR 7: (parser) Read dates`. */
function happened(event: any) {
  const name = title(event.text ?? event.task)
  const what = line(event.event).replace(/-/g, ' ')
  if (!what || what === 'changed') return title(event.message)
  return [what, event.pr && `PR ${event.pr}${name ? ':' : ''}`, name || (!event.pr && title(event.message))]
    .filter(Boolean).join(' ')
}

/** A bar of `done` out of `all`, with the figure beside it, so that it is not told by color alone. */
function bar(draw: Draw, done: number, all: number, room: number, color = 'success') {
  const { Box, Text } = draw.ui
  const width = Math.max(4, room)
  const filled = all > 0 ? Math.round(width * Math.min(1, done / all)) : 0
  return (
    <Box flexDirection="row" flexShrink={0}>
      <Text mono color={color}>{'█'.repeat(filled)}</Text>
      <Text mono color="inactive">{'░'.repeat(width - filled)}</Text>
    </Box>
  )
}

/** Columns as wide as their longest cell. The last one that is text takes what is left. */
function table(draw: Draw, heads: string[], rows: any[][], stretch = heads.length - 1) {
  const cells = rows.map(row => row.map(cell => line(cell)))
  const widths = heads.map((head, at) => Math.max(head.length, ...cells.map(row => row[at]!.length)))
  const kept: number[] = []
  let room = draw.columns - Math.min(widths[stretch] ?? 0, Math.max(16, Math.floor(draw.columns / 2))) - 1
  heads.forEach((_, at) => {
    if (at === stretch) return void kept.push(at)
    if (widths[at]! + 1 > room) return
    room -= widths[at]! + 1
    kept.push(at)
  })
  const numbers = heads.map((_, at) => cells.length > 0 && cells.every(row => /^[-$\d.,% ]*$/.test(row[at]!)))
  const drawn = (row: string[], style: any) => Line(draw, kept.map(at => at === stretch
    ? words(draw, row[at], style)
    : words(draw, row[at], { ...style, mono: true, width: widths[at], right: numbers[at] })))
  const left = heads.filter((_, at) => !kept.includes(at))
  return [drawn(heads, { dimColor: true }), ...cells.map(row => drawn(row, {})),
    left.length && Line(draw, [words(draw, `no room for: ${left.join(', ')}`, { dimColor: true })])]
}

function next(draw: Draw, command: any) {
  return command ? Line(draw, [fixed(draw, '  ❯', { dimColor: true }),
    words(draw, command, { color: 'suggestion', mono: true })]) : null
}

function mark(draw: Draw, state: string) {
  const [glyph, color] = MARKS[state] ?? ['·', undefined]
  return fixed(draw, glyph, { color })
}

function warnings(draw: Draw, texts: any[]) {
  return texts.filter(Boolean).map(text => Line(draw, [fixed(draw, '!', { color: 'warning', weight: 'bold' }),
    words(draw, text, { color: 'warning', wrap: 'wrap', maxLines: 3 })]))
}

const CHECKS: Record<string, [string, string | undefined, string]> = {
  passed: ['✔', 'success', 'tests passed'], failed: ['✕', 'error', 'tests failed'],
  running: ['◌', 'warning', 'tests running'], none: ['·', undefined, 'no tests'],
  unknown: ['?', undefined, 'tests unknown'],
}

function progress(draw: Draw, tasks: any) {
  const all = Object.values(tasks ?? {}).reduce((sum: number, one: any) => sum + Number(one || 0), 0) as number
  const done = Number(tasks?.finished ?? 0)
  const others = Object.entries(tasks ?? {}).filter(([name, count]) => count && name !== 'finished')
  return [
    Line(draw, [bar(draw, done, all, Math.min(40, draw.columns - 16)),
      words(draw, `${done} of ${all} done`, { weight: 'bold' })]),
    others.length ? Line(draw, others.flatMap(([name, count]) =>
      [mark(draw, name), fixed(draw, `${count} ${name}`, { dimColor: true })])) : null,
  ].filter(Boolean)
}

function overview(facts: any, draw: Draw) {
  const waiting = list(facts.waiting_for_lead).flatMap((item, at) => {
    const [glyph, color, says] = CHECKS[item.checks] ?? ['●', 'claude', '']
    const text = says ? line(item.text).replace(/^(checks \w+|no checks): /, '') : item.text
    return [Line(draw, [fixed(draw, glyph, { color }), words(draw, text, { weight: 'bold' }),
      says && fixed(draw, says, { color })], `waiting ${at}`), next(draw, item.command)]
  })
  const working = list(facts.working).map((item, at) => {
    const asked = item.state !== 'working'
    return Line(draw, [fixed(draw, item.expired ? '✕' : asked ? '↻' : '▶',
      { color: item.expired ? 'error' : asked ? 'warning' : 'claude' }),
      fixed(draw, item.worker, { weight: 'bold' }), words(draw, title(item.text)),
      fixed(draw, [item.on_offer_since ? 'on offer' : item.expired ? 'claim expired' : asked
        ? 'changes requested' : '', since(draw, item.since)].filter(Boolean).join(' '),
      { dimColor: true })], `working ${at}`)
  })
  const events = list(facts.events)
  const sprint = facts.sprint ?? {}
  const name = sprint.open ?? sprint.closing
  return [
    ...warnings(draw, [facts.github_error && `Not all of GitHub was read, so missing: ${
      list(facts.missing).join(', ') || facts.github_error}`,
    facts.problems && `${many(facts.problems, 'problem')} to settle, see status`]),
    part(draw, name ? `Sprint ${line(name).replace(/^sprint\//, '')}${sprint.open ? '' : ' (closing)'}` : 'Tasks',
      null, progress(draw, sprint.tasks), 'no tasks', 'sprint'),
    part(draw, 'Waiting for you', list(facts.waiting_for_lead).length, waiting, 'nothing ✔', 'status'),
    part(draw, 'At work', working.length, working, 'nobody', 'who'),
    part(draw, 'Latest', null, events.slice(0, 8).map((event, at) => Line(draw, [
      words(draw, since(draw, event.at), { width: 7, dimColor: true }),
      mark(draw, event.event === 'merged' ? 'finished' : event.event === 'submitted' ? 'awaiting review'
        : event.event === 'claimed' ? 'claimed' : ''),
      words(draw, `${event.worker ? `${event.worker} ` : ''}${happened(event)}`),
    ], `event ${at}`)), 'nothing in the last 24 hours', 'show'),
  ]
}

/** The title of an item, which opens another look if the item says so. A `›` marks those that do. */
function titled(draw: Draw, item: Item, style: any = {}) {
  const open = item.open ? draw.go(item.open) : undefined
  const { Button } = draw.ui
  if (open) return <Button key={`command ${item.open}`} plain onPress={open}>{`${item.title} ›`.padEnd(style.width ?? 0)}</Button>
  // The look on screen has no button to itself, but must not look like one that cannot be opened.
  if (item.open && item.open === draw.here) return words(draw, `[${item.title}]`, { ...style, weight: 'bold' })
  return words(draw, item.title, item.open ? { ...style, weight: undefined, dimColor: true } : style)
}

const marked = (draw: Draw, item: Item) => item.state ? mark(draw, item.state) : null
const longest = (texts: string[]) => Math.max(1, ...texts.map(one => one.length))
const figure = (item: Item) => item.of ? `${item.value}/${item.of}` : item.value
/** The first field that a text shows, as the head of its column. */
const headOf = (text: any) => ([text].flat().join(' ').match(/{\^?([^{}?!=:]+)(?::\w+)?}/)?.[1] ?? 'name')
  .replace(/^\*$/, 'name').replace(/^.*\./, '').replace(/_/g, ' ')
/** A number says little without the name of its column. */
const named = (one: Detail) => one.texts.map(text => /^[\d.]+$/.test(text) ? `${one.name} ${text}` : text).join(', ')
const beside = (details: Detail[]) => details.map(named).filter(Boolean).join(' · ')
const worth = (item: Item, part: Part) => !item.value ? '' : item.of ? figure(item) : `${item.value} ${headOf(part.value)}`

/** Whether the records can differ in this, since it has a field. */
const varies = (text: Part['state']) => [text ?? ''].flat().join('').includes('{')

type Archetypal = (draw: Draw, items: Item[], part: Part) => any[]

const cards: Archetypal = (draw, items, part) => items.flatMap(item => {
  const under = beside(item.details.filter(one => !one.isList))
  const indented = (text: string, style: any) => Line(draw, [fixed(draw, ' '), words(draw, text, style)])
  return [
    Line(draw, [marked(draw, item), titled(draw, item, { weight: 'bold' }),
      item.of && bar(draw, Number(item.value) || 0, Number(item.of), Math.min(8, Number(item.of) * 2)),
      item.value && fixed(draw, worth(item, part), { dimColor: true }),
      ...item.aside.flatMap(one => one.texts).map(one => fixed(draw, one, { dimColor: true }))]),
    under && indented(under, { dimColor: true }),
    ...item.details.filter(one => one.isList).flatMap(one => one.texts).map(one => indented(one, {})),
    next(draw, item.command),
  ]
})

const board: Archetypal = (draw, items, it) => {
  const order = Object.keys(MARKS)
  const place = (state: string) => order.includes(state) ? order.indexOf(state) : order.length
  return [...new Set(items.map(item => item.state))].sort((a, b) => place(a) - place(b)).map(state => {
    const those = items.filter(item => item.state === state)
    return part(draw, state ? state[0]!.toUpperCase() + state.slice(1) : 'Other', those.length, cards(draw, those, it))
  })
}

const bars: Archetypal = (draw, items) => {
  const amount = (item: Item) => Number(item.value) || 0
  const most = Math.max(0, ...items.map(amount))
  const names = Math.min(20, longest(items.map(item => item.title)))
  const figures = longest(items.map(figure))
  // Those with a limit of their own stay in their order, since their numbers do not compare.
  const sorted = items.some(item => item.of) ? items : [...items].sort((a, b) => amount(b) - amount(a))
  return sorted.flatMap(item => [Line(draw, [marked(draw, item), titled(draw, item, { width: names }),
    bar(draw, amount(item), Number(item.of) || most, Math.max(6, Math.min(30, draw.columns - names - figures - 33)), 'claude'),
    words(draw, figure(item) || '-', { width: figures, right: true, mono: true, weight: 'bold' }),
    words(draw, beside([...item.aside, ...item.details]), { dimColor: true })]), next(draw, item.command)])
}

/** The names stand in a column if the details are longer, and otherwise the details do. */
const checklist: Archetypal = (draw, items, part) => {
  const about = (item: Item) => [worth(item, part), beside([...item.aside, ...item.details])].filter(Boolean).join(' · ')
  // An action, such as `sprint open`, stands under its command.
  const isAction = (item: Item) => item.open.includes(' ')
  const opens = (item: Item) => {
    const command = item.open.split(' ')[0]!
    return Number(!!command && (command === draw.here || !!draw.go(command)))
  }
  // Those that can be opened come first.
  const sorted = [...items].sort((a, b) => opens(b) - opens(a))
  const half = Math.floor(draw.columns / 2)
  // A name that opens something has two more cells, for its mark or its indent.
  const names = longest(items.map(item => item.open ? `${item.title}  ` : item.title))
  const details = longest(items.map(about))
  const isNamed = names <= details
  const { Box } = draw.ui
  const named = (item: Item) => {
    const indent = isAction(item) ? 2 : 0
    const name = titled(draw, item, isNamed ? { width: Math.min(names, half) - indent, weight: 'bold' } : {})
    return indent ? <Box paddingLeft={indent} flexShrink={isNamed ? 0 : 1} flexGrow={isNamed ? 0 : 1} minWidth={0}>{name}</Box> : name
  }
  return sorted.flatMap(item => [Line(draw, [marked(draw, item),
    named(item),
    about(item) && words(draw, about(item), { dimColor: true, ...!isNamed && { width: Math.min(details, half) } }),
  ]), next(draw, item.command)])
}

const columns: Archetypal = (draw, items, part) => {
  const all = [
    [headOf(part.title), (item: Item) => item.title],
    varies(part.state) && ['state', (item: Item) => item.state],
    part.value && [headOf(part.value), figure],
    ...[...Object.keys(part.aside ?? {}), ...Object.keys(part.details ?? {})].map(name => [name, (item: Item) =>
      [...item.aside, ...item.details].find(one => one.name === name)!.texts.join(', ')]),
    part.command && ['next step', (item: Item) => item.command],
  ].filter(Boolean) as [string, (item: Item) => string][]
  const used = all.filter(([, cell]) => items.some(cell))
  const wide = used.map(([, cell]) => longest(items.map(cell)))
  return table(draw, used.map(([head]) => head), items.map(item => used.map(([, cell]) => cell(item) || '-')),
    wide.indexOf(Math.max(...wide)))
}

const ARCHETYPES: Record<Archetype, Archetypal> = { board, cards, bars, checklist, table: columns }

const partsOf = (look: Described): Part[] => look.parts ?? [look]
/** Whether the part has the fields that an archetype is about. */
const FITS: Record<Archetype, (part: Part) => boolean> = {
  board: part => !!part.from?.endsWith('[]') && varies(part.state),
  cards: part => !!part.details,
  bars: part => !!part.value,
  checklist: part => !!(part.state || part.details),
  table: part => !!part.details,
}

function described(look: Described, as: Archetype, name: string, facts: any, draw: Draw) {
  const one = (it: Part, scope: Scope) => {
    const own = it.as ?? look.as
    const how = as !== look.as && FITS[as](it) ? as : own
    const items = it.counts ? [] : itemsOf(it, scope, draw.at)
    const counts = it.counts && valueAt(it.counts, scope)
    if (it.optional && !items.length) return null
    const shown = items.slice(0, it.limit ?? items.length)
    const rows = counts ? progress(draw, counts) : shown.length ? ARCHETYPES[how](draw, shown, it) : []
    const more = items.length - shown.length
    return part(draw, textOf(it.name, scope, draw.at), !it.uncounted && /\[]$|\*$/.test(it.from ?? '') ? items.length : null,
      [...rows, more && Line(draw, [words(draw, `and ${more} more: workq ${name}`, { dimColor: true })])].filter(Boolean),
      textOf(it.empty, scope, draw.at) || 'nothing', it.to)
  }
  const scope = { facts, record: facts, name: '' }
  return [
    ...warnings(draw, (look.warn ?? []).flatMap(path => valueAt(path, scope))),
    ...partsOf(look).flatMap(it => it.each
      ? list(valueAt(it.each.slice(0, -2), scope)).map(record => one(it, { ...scope, record })) : [one(it, scope)]),
  ]
}

const isPlain = (one: any) => one === null || typeof one !== 'object'
const said = (one: any) => one == null || one === '' ? '-' : one === true ? 'yes' : one === false ? 'no'
  : /^\d{4}-\d\d-\d\dT\d\d:/.test(one) ? day(one) : title(one)

/** The plain values of a record. Those of a record in it, or of a list of one, come by their own names. */
function flat(record: any, found: Record<string, any> = {}, prefix = ''): Record<string, any> {
  for (const [key, value] of Object.entries(record ?? {})) {
    const inner = Array.isArray(value) && value.length === 1 ? value[0] : value
    const name = key in found ? `${prefix}${key}` : key
    if (isPlain(inner)) found[name] = inner
    else if (!Array.isArray(inner)) flat(inner, found, `${key} `)
    else if (inner.length) found[name] = isPlain(inner[0]) ? inner.join(', ') : `${inner.length} of them`
  }
  return found
}

const isList = (one: any) => Array.isArray(one) && one.length > 1 && !isPlain(one[0])

/** Draw any JSON: lists of records as tables, and the rest as names with values. */
export function anything(facts: any, draw: Draw, depth = 0): any[] {
  if (isPlain(facts)) return [Line(draw, [words(draw, said(facts))])]
  if (Array.isArray(facts)) {
    if (!facts.length) return [Line(draw, [words(draw, 'none', { dimColor: true })])]
    if (facts.every(isPlain)) return facts.map(one => Line(draw, [fixed(draw, '·'), words(draw, said(one))]))
    // Records that mostly have lists of their own get a part each. One odd record does not do that.
    const nested = facts.filter(one => !isPlain(one) && Object.values(one).some(isList))
    if (depth < 4 && nested.length * 2 > facts.length) {
      return facts.flatMap(one => anything(one, draw, depth + 1))
    }
    const shown = facts.slice(0, MOST)
    const rows = shown.map(one => isPlain(one) ? { value: one } : flat(one))
    const names = [...new Set(rows.flatMap(row => Object.keys(row)))]
      .filter(name => rows.some(row => row[name] != null && row[name] !== ''))
    // The longest column takes the room that is left, at the end.
    const longest = (name: string) => Math.max(...rows.map(row => said(row[name]).length))
    const last = names.reduce((best, name) => longest(name) > longest(best) ? name : best, names[0]!)
    const heads = [...names.filter(name => name !== last), last]
    if (!names.length) return [Line(draw, [words(draw, many(facts.length, 'record'), { dimColor: true })])]
    return [...table(draw, heads.map(head => head.replace(/_/g, ' ')), rows.map(row => heads.map(head => said(row[head])))),
      facts.length > MOST && Line(draw, [words(draw, `and ${facts.length - MOST} more`, { dimColor: true })])]
  }
  const names = Object.keys(facts)
  const width = Math.min(24, Math.max(1, ...names.filter(name => isPlain(facts[name])).map(name => name.length)))
  return names.flatMap(name => isPlain(facts[name])
    ? [Line(draw, [words(draw, name.replace(/_/g, ' '), { width, dimColor: true }), words(draw, said(facts[name]))])]
    : depth > 3 ? [Line(draw, [words(draw, `${name}: ${JSON.stringify(facts[name])}`, { dimColor: true })])]
      : [part(draw, name.replace(/_/g, ' '), null, Array.isArray(facts[name]) && !facts[name].length ? []
        : anything(facts[name], draw, depth + 1), 'none')])
}

/** How a look can be drawn: first as it was designed, then in the other ways that change it, then plainly. */
export function stylesOf(name: string): string[] {
  if (name === 'overview') return ['designed', 'plain']
  const look = Object.hasOwn(LOOKS, name) ? LOOKS[name] : undefined
  if (!look) return ['plain']
  const others = (Object.keys(ARCHETYPES) as Archetype[]).filter(as => as !== look.as
    && partsOf(look).some(it => FITS[as](it) && (it.as ?? look.as) !== as))
  return [look.as, ...others, 'plain']
}

/** Those that start as designed. `commands` does because its names lead to the other looks. */
const DESIGNED = ['overview', 'status', 'who', 'commands']

/** The style of a look, if the person chose `chosen`. Earlier versions kept `designed` for every look. */
export function styleOf(name: string, chosen?: string): string {
  const styles = stylesOf(name)
  if (chosen && styles.includes(chosen)) return chosen
  return chosen || DESIGNED.includes(name) ? styles[0]! : 'plain'
}

/** Draw the facts of a look in one of its designs. This fails if the facts are not as expected. */
export function design(name: string, style: string, facts: any, how: Draw): any[] {
  if (name === 'overview') return overview(facts, how).filter(Boolean)
  const draw = { ...how, here: name }
  if (name !== 'commands') return described(LOOKS[name]!, style as Archetype, name, facts, draw).filter(Boolean)
  // A table has no names to click.
  const legend = style !== 'table' && Line(draw, [words(draw, 'Names with › open a look', { dimColor: true })])
  return [legend, ...described(LOOKS[name]!, style as Archetype, name, listing(facts), draw)].filter(Boolean)
}

/** Draw the facts of a look. Facts that its design cannot draw are drawn plainly. */
export function draw(name: string, style: string, facts: any, how: Draw): any[] {
  if (style !== 'plain') {
    try {
      return design(name, style, facts, how)
    } catch { /* drawn plainly below */ }
  }
  return anything(facts, how).filter(Boolean)
}
