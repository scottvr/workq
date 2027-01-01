// How the facts of each look are drawn. A view gets plain data and changes nothing. A look without a
// design here is drawn by `anything`, so that a new command of workq needs no change, and so is each
// other look when the person switches it to plain. Every field that a design reads is in
// ../tests/fields.ts, and a test of workq fails if workq no longer gives it.

export type Draw = {
  ui: any
  columns: number
  /** When the facts are from, in milliseconds. */
  at: number
  /** Show another look, if this workq has it. */
  go: (name: string) => (() => void) | undefined
}
type View = (facts: any, draw: Draw) => any

const MARKS: Record<string, [string, string | undefined]> = {
  available: ['○', 'suggestion'], waiting: ['…', 'inactive'], claimed: ['▶', 'claude'],
  'awaiting review': ['◆', 'warning'], paused: ['‖', 'inactive'], blocked: ['✕', 'error'],
  finished: ['✔', 'success'],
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

export function span(milliseconds: number): string {
  const minutes = Math.max(0, Math.floor(milliseconds / 60_000))
  if (minutes < 1) return 'now'
  if (minutes < 60) return `${minutes}m`
  const hours = Math.floor(minutes / 60)
  return hours < 48 ? `${hours}h ${minutes % 60}m` : `${Math.floor(hours / 24)}d`
}

const many = (count: number, one: string, more = `${one}s`) => `${count} ${count === 1 ? one : more}`
const list = (value: any): any[] => Array.isArray(value) ? value : []
const line = (value: any) => String(value ?? '').replace(/\s+/g, ' ').trim()
/** A task's text without what follows its first sentence or two: why, needs and steps. */
const title = (text: any) => line(text).split(/ (?:Why|Needs|Done when|Not part of this|Workq|Takeover):/)[0]!
const since = (draw: Draw, time: any) => time ? span(draw.at - Date.parse(time)) : ''
const day = (time: any) => line(time).slice(0, 16).replace('T', ' ')

function Line({ ui, columns }: Draw, parts: any[], key?: string) {
  const { Box } = ui
  return <Box key={key} flexDirection="row" gap={1} width={columns}>{parts.filter(Boolean)}</Box>
}

function words({ ui }: Draw, text: any, style: any = {}) {
  const { Box, Text } = ui
  const { width, ...rest } = style
  const drawn = <Text wrap="truncate-end" maxLines={1} {...rest}>{line(text) || ' '}</Text>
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
      <Box flexDirection="row" gap={1}>
        <Text weight="bold">{name}</Text>
        {count ? <Text color="claude">{String(count)}</Text> : null}
        {!rows.length && <Text dimColor>{empty}</Text>}
        {open && <Button key={`open ${to} from ${name}`} plain dimColor onPress={open}>{`${to} ›`}</Button>}
      </Box>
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
    : words(draw, numbers[at] ? row[at]!.padStart(widths[at]!) : row[at],
      { ...style, mono: true, width: widths[at] })))
  const top = heads.map((head, at) => numbers[at] && at !== stretch ? head.padStart(widths[at]!) : head)
  const left = heads.filter((_, at) => !kept.includes(at))
  return [drawn(top, { dimColor: true }), ...cells.map(row => drawn(row, {})),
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

const overview: View = (facts, draw) => {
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

const status: View = (facts, draw) => {
  const tasks = list(facts.tasks)
  const groups = ['awaiting review', 'claimed', 'available', 'waiting', 'paused', 'blocked']
  const states = [...groups, ...new Set(tasks.map(task => task.state).filter(one => !groups.includes(one)))]
  return [
    ...warnings(draw, [facts.github_error, ...list(facts.problems)]),
    ...states.map(state => {
      const those = tasks.filter(task => task.state === state)
      return those.length ? part(draw, state[0]!.toUpperCase() + state.slice(1), those.length,
        those.flatMap(task => [
          Line(draw, [mark(draw, state), words(draw, title(task.text), { weight: 'bold' }),
            task.steps ? bar(draw, task.steps_done ?? 0, task.steps, Math.min(8, task.steps * 2)) : null,
            task.steps ? fixed(draw, `${task.steps_done ?? '?'}/${task.steps}`, { dimColor: true }) : null]),
          Line(draw, [fixed(draw, ' '), words(draw, task.claim && state !== 'available'
            ? [task.claim.worker, task.claim.pr && `PR ${task.claim.pr}`,
              task.changes_requested && 'changes requested',
              task.on_offer_since && `on offer since ${day(task.on_offer_since)}`,
              state === 'claimed' && `lease until ${day(task.claim.expires_at).slice(11)} UTC`]
              .filter(Boolean).join(' · ')
            : task.reason || 'free for anyone', { dimColor: true })]),
        ])) : null
    }).filter(Boolean),
    !tasks.length && part(draw, 'Tasks', null, [], `none open on ${facts.target ?? 'any branch'}`),
  ]
}

const who: View = (facts, draw) => [
  ...warnings(draw, [facts.github_error]),
  part(draw, 'In the last 24 hours', list(facts.people).length, list(facts.people).flatMap(one => [
    Line(draw, [fixed(draw, list(one.holds).length ? '▶' : '○', { color: list(one.holds).length ? 'claude' : 'inactive' }),
      words(draw, one.worker ?? one.name, { weight: 'bold' }),
      fixed(draw, one.login ? `@${one.login}` : '', { dimColor: true }),
      fixed(draw, since(draw, one.last?.at), { dimColor: true })]),
    ...list(one.holds).map(held => Line(draw, [fixed(draw, ' '),
      words(draw, `${line(held.state ?? 'holds').replace(/-/g, ' ')}: ${title(held.text ?? held.task)}`)])),
    !list(one.holds).length && Line(draw, [fixed(draw, ' '),
      words(draw, happened({ event: one.last?.event, pr: one.last?.pr, message: one.last?.message,
        task: one.last?.pr ? null : one.last?.task }), { dimColor: true })]),
  ]), 'nobody'),
]

const sprint: View = (facts, draw) => {
  const short = (one: any) => line(one?.branch).replace(/^sprint\//, '')
  const past = (one: any) => Line(draw, [mark(draw, 'finished'), words(draw, short(one)),
    fixed(draw, list(one.pull_requests).map(pull => `PR ${pull.number} ${pull.state}`).join(', '),
      { dimColor: true }), fixed(draw, day(one.opened_at).slice(0, 10), { dimColor: true })])
  return [
    ...warnings(draw, [facts.github_error, ...list(facts.advice)]),
    facts.open ? part(draw, short(facts.open), null, progress(draw, facts.open.tasks), 'no tasks', 'status')
      : part(draw, 'Open sprint', null, [], `none, new work goes to ${facts.target ?? 'no branch'}`),
    facts.closing && part(draw, 'Closing', null, [Line(draw, [fixed(draw, '◌', { color: 'warning' }),
      words(draw, short(facts.closing))])]),
    list(facts.delivering).length > 0 && part(draw, 'Waiting to be merged', facts.delivering.length,
      facts.delivering.map(past)),
    part(draw, 'Past sprints', list(facts.past).length, list(facts.past).map(past), 'none'),
  ]
}

const show: View = (facts, draw) => {
  const tasks = [...list(facts.tasks)].sort((a, b) => line(b.merged_at).localeCompare(line(a.merged_at)))
  const shown = tasks.slice(0, MOST)
  return [
    ...warnings(draw, [facts.github_error]),
    part(draw, 'Finished tasks', tasks.length, [
      ...shown.map(task => Line(draw, [mark(draw, 'finished'), words(draw, title(task.text)),
        fixed(draw, task.worker ?? '', { dimColor: true }), fixed(draw, task.pr ? `#${task.pr}` : '', { color: 'suggestion' }),
        fixed(draw, day(task.merged_at).slice(5, 10), { dimColor: true })])),
      tasks.length > shown.length && Line(draw, [words(draw,
        `and ${tasks.length - shown.length} older: workq show`, { dimColor: true })]),
    ].filter(Boolean), 'none yet', 'summary'),
  ]
}

const summary: View = (facts, draw) => {
  const groups = [...list(facts.groups)].sort((a, b) => (b.finished ?? 0) - (a.finished ?? 0))
  const most = Math.max(1, ...groups.map(one => one.finished ?? 0))
  const names = Math.min(20, Math.max(6, ...groups.map(one => line(one[facts.by]).length)))
  return [
    ...warnings(draw, [facts.github_error, facts.model_note]),
    part(draw, `Finished tasks by ${facts.by ?? 'worker'}`, null, groups.map(one => Line(draw, [
      words(draw, one[facts.by] ?? 'unknown', { width: names }),
      bar(draw, one.finished ?? 0, most, Math.max(6, Math.min(30, draw.columns - names - 34)), 'claude'),
      fixed(draw, String(one.finished ?? 0).padStart(3), { mono: true, weight: 'bold' }),
      words(draw, [`${one.accepted_without_changes ?? 0} without changes`,
        one.rejected && `${one.rejected} rejected`, one.expired && `${one.expired} expired`,
        one.median_claim_to_submission_seconds != null
          && `median ${span(one.median_claim_to_submission_seconds * 1000)}`].filter(Boolean).join(' · '),
      { dimColor: true })])), 'nobody yet'),
  ]
}

const propose: View = (facts, draw) => [
  part(draw, 'Open proposals', list(facts.proposals).length, list(facts.proposals).flatMap(one => [
    Line(draw, [fixed(draw, `#${one.number}`, { color: 'suggestion' }), words(draw,
      line(one.title).replace(/^\[workq-proposal \w+\] /, ''), { weight: 'bold' }),
    fixed(draw, one.kind, { dimColor: true })]),
    Line(draw, [fixed(draw, ' '), words(draw, `by ${one.author}, ${one.may_write == null
      ? 'write access unknown' : one.may_write ? 'has write access' : 'no write access'}`, { dimColor: true })]),
    next(draw, `workq propose --show ${one.number}`),
  ]), 'none'),
]

const hold: View = (facts, draw) => [
  part(draw, 'Held tasks', list(facts.holds).length, list(facts.holds).flatMap(one => [
    Line(draw, [fixed(draw, '◆', { color: 'warning' }), words(draw, title(one.text), { weight: 'bold' })]),
    Line(draw, [fixed(draw, ' '), words(draw, `for ${one.for}, until ${day(one.expires_at)} UTC`, { dimColor: true })]),
  ]), 'none'),
]

const worker: View = (facts, draw) => {
  const may = facts.next_run ?? {}
  return [
    part(draw, 'Workers up on this computer', list(facts.workers).length,
      list(facts.workers).map(one => Line(draw, [
        mark(draw, one.state === 'runs-agent' ? 'claimed' : 'waiting'), fixed(draw, one.worker, { weight: 'bold' }),
        words(draw, `${line(one.state).replace(/-/g, ' ')}${one.until ? ` until ${day(one.until)}` : ''}`),
        fixed(draw, one.repo, { dimColor: true })])), 'none'),
    part(draw, 'Agents running', list(facts.running).length,
      list(facts.running).map(one => Line(draw, [mark(draw, 'claimed'),
        fixed(draw, one.worker, { weight: 'bold' }), words(draw, one.task),
        fixed(draw, `since ${day(one.started)}`, { dimColor: true })])), 'none'),
    part(draw, 'Today', null, [
      Line(draw, [bar(draw, list(facts.runs_today).length, facts.tasks_per_day ?? 0, 12, 'claude'),
        words(draw, `${list(facts.runs_today).length} of ${many(facts.tasks_per_day ?? 0, 'task')}`)]),
      Line(draw, [fixed(draw, may.may_start_now ? '✔' : '‖', { color: may.may_start_now ? 'success' : 'warning' }),
        words(draw, may.may_start_now ? 'the next task may start now'
          : [may.reason, may.when && `next: ${day(may.when)}`].filter(Boolean).join(', '))]),
      Line(draw, [words(draw, `hours ${facts.hours} · at most ${facts.minutes_per_task} minutes for a task`,
        { dimColor: true })]),
    ]),
  ]
}

const yes = (draw: Draw, good: boolean, text: any) => Line(draw, [
  fixed(draw, good ? '✔' : '○', { color: good ? 'success' : 'inactive' }), words(draw, text)])

const settings: View = (facts, draw) => {
  const chats = Object.entries(facts.settings?.chat ?? {}) as [string, any][]
  const wrong = [...list(facts.errors), ...list(facts.warnings)]
  return [
    ...warnings(draw, wrong),
    part(draw, 'Lead', null, facts.lead ? [yes(draw, !!facts.lead.you, facts.lead.you
      ? `you are a lead, as @${facts.lead.login}` : `you are not a lead; ${list(facts.lead.logins).join(', ')}`),
    ...warnings(draw, [facts.lead.problem])] : [], 'no list, so anybody with write access can run its commands'),
    part(draw, 'Chat', chats.length, chats.map(([name, chat]) => yes(draw, !!facts.chat?.[name]?.allowed,
      `${name}: ${chat.protocol} ${chat.channel ?? ''} ${chat.use}, ${facts.chat?.[name]?.allowed
        ? 'allowed here' : 'not allowed here'}`)), 'none'),
    part(draw, 'Worker', null, facts.worker ? [yes(draw, !!facts.worker.allowed,
      facts.worker.allowed ? `${many(facts.worker.settings?.tasks_per_day ?? 0, 'task')} a day, ${facts.worker.settings?.hours}`
        : 'no command to run')] : [], 'not set up on this computer'),
    'takeover_after' in facts && part(draw, 'Takeover', null, facts.takeover_after
      ? [yes(draw, true, `on offer after ${facts.takeover_after} hours without an answer`)] : [], 'nothing is offered'),
    part(draw, 'Files', null, [yes(draw, !!facts.repo?.present, `${facts.repo?.path} on ${facts.repo?.branch}`),
      yes(draw, !!facts.operator?.present, facts.operator?.path)]),
  ]
}

const setup: View = (facts, draw) => {
  const names = Math.max(4, ...list(facts.checks).map(one => line(one.name).length))
  return [
  part(draw, facts.ok ? 'Everything is set up' : 'Something is missing', null, list(facts.checks).flatMap(one => {
    const [glyph, color] = one.status === 'ok' ? ['✔', 'success']
      : one.status === 'skipped' ? ['·', 'inactive'] : ['✕', 'error']
    return [Line(draw, [fixed(draw, glyph, { color }),
    words(draw, one.name, { width: names, weight: 'bold' }), words(draw, one.detail, { dimColor: true })]), next(draw, one.fix)]
  })),
  ]
}

const prices: View = (facts, draw) => [
  ...list(facts.providers).map(one => part(draw, one.provider, list(one.models).length, [
    ...table(draw, ['model', 'input', 'output', 'expires'], list(one.models).map(model => [model.model,
      model.tiers?.[0]?.rates?.input ?? '-', model.tiers?.[0]?.rates?.output ?? '-',
      model.expired ? 'EXPIRED' : model.expires]), 0)], 'none')),
  Line(draw, [words(draw, facts.unit, { dimColor: true })]),
]

const ledger: View = (facts, draw) => [
  part(draw, `Reserved: $${facts.total_usd ?? '0'}`, list(facts.reservations).length,
    list(facts.reservations).length ? table(draw, ['id', 'usd', 'provider', 'reserved', 'task'],
      list(facts.reservations).map(one => [one.id, one.bound_usd, one.provider, day(one.reserved_at), one.task])) : [],
    'nothing is reserved'),
]

const commands: View = (facts, draw) => {
  const { Button } = draw.ui
  // Those with a look first, since a click opens them.
  const all = [...list(facts.commands)].sort((a, b) => Number(!!draw.go(b.name)) - Number(!!draw.go(a.name)))
  const width = Math.max(8, ...all.map(one => line(one.name).length))
  return [part(draw, `workq ${facts.version ?? ''}`, all.length, all.map(one => {
    const open = draw.go(one.name)
    return Line(draw, [open ? <Button key={`command ${one.name}`} plain onPress={open}>{line(one.name).padEnd(width)}</Button>
      : words(draw, one.name, { width, mono: true, dimColor: true }), words(draw, one.help)])
  }))]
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

const VIEWS: Record<string, View> = {
  overview, status, who, sprint, show, summary, propose, hold, worker, settings,
  'check-setup': setup, prices, ledger, commands,
}

export type Style = 'designed' | 'plain'

/** Those that start designed. `commands` does because its names lead to the other looks. */
const DESIGNED = ['overview', 'status', 'who', 'commands']

export const hasDesign = (name: string) => Object.hasOwn(VIEWS, name)
export const firstStyle = (name: string): Style => DESIGNED.includes(name) ? 'designed' : 'plain'

/** Draw the facts of a look. Facts that its design cannot draw are drawn plainly. */
export function draw(name: string, style: Style, facts: any, how: Draw): any[] {
  if (style === 'designed' && hasDesign(name)) {
    try {
      return VIEWS[name]!(facts, how).filter(Boolean)
    } catch { /* drawn plainly below */ }
  }
  return anything(facts, how).filter(Boolean)
}
