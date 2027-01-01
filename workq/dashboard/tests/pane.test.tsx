// Run with `claude plugin test workq/dashboard`. It makes no model call and runs no workq.
import { expect, mock, test } from 'claude-code/testing'

import { fields } from './fields'
import { fieldsOf, textOf } from '../hooks/describe'
import { LOOKS } from '../hooks/looks'
import { design, stylesOf } from '../hooks/views'
import { FACTS, SPECIAL } from './facts'

const SURFACES = ['terminal', 'desktop', 'vscode', 'mobile'] as const
const pane = (bodyColumns = 80) => ({
  plugin: 'workq-pane', component: 'Pane', requestId: 'workq',
  props: {
    title: 'workq', isFocused: false, bodyColumns, placement: 'dock',
    scroll: { offset: 0, bodyRows: 20 }, view: {},
  },
}) as const

const look = (name: string, overview: number | null = null, glance: string[] = []) =>
  ({ name, help: `help of ${name}`, glance, data: [...glance, '--json'], overview })
// The looks of workq, one that the dashboard does not know, one without data, and no look at all.
const COMMANDS = [
  ...Object.keys(FACTS).filter(name => !['overview', 'status', 'worker'].includes(name)).map(name => look(name)),
  look('status', 2), look('overview', 1), look('worker', 3, ['--status']),
  { ...look('ancient'), data: null }, { ...look('danger'), glance: null, data: null },
]
const ok = (stdout: string) => ({ exitCode: 0, stdout, stderr: '' })

const DESIGNED = Object.fromEntries(Object.keys(FACTS).map(name => [name, 'designed']))

/** Stand in for Claude Code and workq. `ran` is every command that the dashboard ran. */
function world(on: any, { commands = COMMANDS, format = 1, styles = DESIGNED }: any = {}) {
  const clock = mock.clock(on, { now: Date.parse('2027-01-01T12:00:00Z') })
  mock.store(on, styles ? { styles } : {})
  const it = { clock, ran: [] as string[], isShown: false, commands,
               answer: (name: string): any => ok(FACTS[name] ? JSON.stringify(FACTS[name]) : `${name} says\r\n  this`) }
  on('command.register', () => ({ value: { command: 'workq' } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('ui.open', () => { it.isShown = true; return { value: { isPlaced: true } } })
  on('ui.panes', () => ({ value: it.isShown
    ? [{ id: 'workq', title: 'workq', isShown: true, isFocused: false, isPlaced: true }] : [] }))
  on('process.run', async (_: any, e: any) => {
    const line = e.argv.join(' ')
    it.ran.push(line)
    const said = line.endsWith('commands --json')
      ? ok(JSON.stringify({ format, version: '9.9', commands: it.commands }))
      : await it.answer(e.argv[e.argv.indexOf('workq') + 1])
    return said ? { value: said } : { deny: 'no such program' }  // which rejects, as a real one does
  })
  return it
}
const start = ($: any) => $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
const workq = ($: any, args = '') => $.command.run({ command: 'workq', args })
const texts = async (ui: any) => (await ui.findAll({ type: 'Text' })).map((one: any) => one.text).join('\n')
/** The names in the switch as they stand in a row, with the chosen one in brackets. */
const switched = async (ui: any) => (await ui.findAll({ type: 'Button' }))
  .filter((one: any) => String(one.key).startsWith('style ')).map((one: any) => one.text).join('')
const buttons = async (ui: any) => (await ui.findAll({ type: 'Button' })).map((one: any) => one.text.trim())

/** Open a look and give back all its text, on `surface` in a pane of `columns`. */
async function shown($: any, it: any, name = '', surface = 'terminal', columns = 80) {
  await workq($, name)
  await it.clock.advance(1500)
  const ui = await $.ui.mount({ ...pane(columns), surface })
  await ui.drawn()
  const all = await texts(ui)
  await ui.unmount()
  return all
}

test('nothing runs before /workq', async ($, on) => {
  const it = world(on)
  await start($)
  await it.clock.advance(180_000)
  expect(it.ran).toEqual([])
})

test('/workq opens on the overview and runs nothing else', async ($, on) => {
  const it = world(on)
  await start($)
  const all = await shown($, it)
  expect(it.ran).toEqual(['workq commands --json', 'workq overview --json'])
  for (const part of ['Sprint spring', '2 of 4 done', '1 claimed', 'Waiting for you', 'tests passed',
    'workq review 7', 'tests failed', 'ann', '(parser) Read dates.', 'changes requested 2h 0m', 'claim expired',
    'ann submitted PR 7: (parser) Read dates.', 'merged PR 6: (lexer) Split words.', 'up to date']) {
    expect(all).toContain(part)
  }
  expect(all).not.toContain('Why:')
})

// What has to be in the view of each look.
const SAYS: Record<string, string[]> = {
  status: ['Awaiting review', '(parser) Read dates.', '1/3', 'ann · PR 7 · changes requested',
    'on offer since 2027-01-01 11:00', 'lease until 12:30 UTC', 'free for anyone', 'waits for (parser)', 'line 9 is odd'],
  who: ['ann', '@ann-login', 'working: (parser) Read dates.', 'submitted PR 5'],
  sprint: ['spring', '2 of 4 done', 'Waiting to be merged', 'PR 3 open', 'winter', 'update from main'],
  show: ['Finished tasks', '(lexer) Split words.', 'bob', '#6', '01-01'],
  summary: ['Finished tasks by worker', 'ann', '4 without changes', '1 rejected', 'median 1h 5m'],
  propose: ['#8', 'Faster tests', 'no write access', 'workq propose --show 8'],
  hold: ['(docs) Write a guide.', 'for bob · until 2027-01-02 10:00 UTC'],
  worker: ['ann', 'waits for limit until 2027-01-02 08:00', 'bob', 'wq-2', '1/3', 'outside the hours', 'next: 2027-01-02 08:00'],
  settings: ['you are a lead, as @ann-login', 'main: irc #room', 'allowed here', 'on offer after 12 hours', '3 tasks a day', 'a typo'],
  'check-setup': ['Something is missing', 'gh-login', 'not logged in', 'gh auth login', 'write-access'],
  prices: ['acme', 'big-1', 'small-1', 'EXPIRED', 'USD per million tokens'],
  ledger: ['Reserved: $0.5', '0.5', 'acme'],
  commands: ['workq 9.9', 'help of status', 'help of danger'],
  future: ['three', 'yes', 'left', 'right', 'L1', 'R2'],
}

test('every look has a view that says what matters, on every surface and in any width', async ($, on) => {
  const it = world(on)
  await start($)
  expect(Object.keys(SAYS).sort()).toEqual(Object.keys(FACTS).filter(name => name !== 'overview').sort())
  for (const [name, parts] of Object.entries(SAYS)) {
    it.ran.length = 0
    for (const surface of SURFACES) {
      const all = await shown($, it, name, surface)
      for (const part of parts) expect(`${name}: ${all}`).toContain(part)
    }
    await shown($, it, name, 'terminal', 24)
  }
})

test('every look has a plain view of the same facts, in any width', async ($, on) => {
  const styles = Object.fromEntries(Object.keys(FACTS).map(name => [name, 'plain']))
  const it = world(on, { styles })
  await start($)
  const SHOWN: Record<string, string[]> = {
    summary: ['worker', 'finished', 'ann', '6'], show: ['(lexer) Split words.'], prices: ['big-1', 'odd-1', '2 of them', 'input', '2027-01-28'],
    hold: ['(docs) Write a guide.', 'bob'], ledger: ['0.5', 'acme'], 'check-setup': ['gh-login', 'failed'],
    sprint: ['sprint/spring', 'finished'], propose: ['Faster tests'], status: ['(parser) Read dates.', 'available'],
  }
  for (const name of Object.keys(FACTS)) {
    const all = await shown($, it, name)
    for (const part of SHOWN[name] ?? []) expect(`${name}: ${all}`).toContain(part)
    expect(all).not.toContain('[object')
    const narrow = await shown($, it, name, 'mobile', 24)
    if (name === 'summary') expect(all).toContain('\n       6\n')  // numbers stand under the end of `finished`
    if (name === 'summary') expect(narrow).toContain('no room for: ')
  }
})

test('without a choice, the main looks start designed and the rest plain', async ($, on) => {
  const it = world(on, { styles: null })
  await start($)
  const style = async (name: string) => {
    await workq($, name)
    await it.clock.advance(1500)
    const ui = await $.ui.mount({ ...pane(), surface: 'terminal' })
    const text = (await switched(ui)).trim()
    await ui.unmount()
    return text
  }
  const choice = (chosen: string, all: string) => all.split(' ').map(one => one === chosen ? `[${one}]` : ` ${one} `).join('').trim()
  expect(await style('overview')).toBe('[designed] plain')
  expect(await style('status')).toBe(choice('board', 'board cards bars checklist table plain'))
  expect(await style('who')).toBe(choice('cards', 'cards board checklist table plain'))
  expect(await style('commands')).toBe(choice('checklist', 'checklist cards table plain'))
  expect(await style('summary')).toBe(choice('plain', 'bars cards checklist table plain'))
  expect(await style('hold')).toBe(choice('plain', 'cards checklist table plain'))  // all in one state, and no value
  expect(await style('future')).toBe('')  // there is no design to switch to
})

test('a press on a name chooses that style, whichever is next, and the choice is kept', async ($, on) => {
  const it = world(on, { styles: null })
  await start($)
  await workq($, 'summary')
  await it.clock.advance(1500)
  const ui = await $.ui.mount({ ...pane(), surface: 'terminal' })
  expect(await texts(ui)).not.toContain('█')
  const ran = it.ran.length
  await ui.press({ key: 'style bars' })
  expect(await texts(ui)).toContain('█')
  expect(it.ran.length).toBe(ran)  // it draws the same facts again
  await ui.press({ key: 'style table' })  // two further on
  expect(await switched(ui)).toBe(' bars  cards  checklist [table] plain ')
  await ui.press({ key: 'style cards' })  // and back
  expect(await texts(ui)).toContain('6 finished')
  expect(await texts(ui)).not.toContain('█')
  await ui.unmount()
  await workq($, 'summary')  // reads the choices from the store, as a new session does
  const again = await $.ui.mount({ ...pane(), surface: 'terminal' })
  expect(await switched(again)).toBe(' bars [cards] checklist  table  plain ')
  await again.press({ key: 'style plain' })
  expect(await switched(again)).toBe(' bars  cards  checklist  table [plain]')
  await again.unmount()
})

/** Wrap facts so that each field that is read from them is put into `read`, as in `tasks[].claim.pr`. */
function watched(facts: any, read: Set<string>, path = ''): any {
  if (facts === null || typeof facts !== 'object') return facts
  return new Proxy(facts, {
    get(target, key) {
      const value = target[key]
      if (typeof key !== 'string' || typeof value === 'function' || (Array.isArray(target) && key === 'length')) return value
      const here = Array.isArray(target) ? `${path}[]` : path ? `${path}.${key}` : key
      if (!Array.isArray(target)) read.add(here)
      return watched(value, read, here)
    },
  })
}

const LOOKED = Object.keys(FACTS).filter(name => name !== 'future')
const BARE = new Proxy({}, { get: (_, key) => String(key) })

/** Draw a look in every style but plain and in any width, and give back the fields that this reads. */
function readBy(name: string): string[] {
  const read = new Set<string>()
  const facts = name === 'commands' ? { version: '9.9', commands: COMMANDS } : FACTS[name]
  for (const one of [facts, SPECIAL[name]].filter(Boolean)) {
    for (const style of stylesOf(name).filter(each => each !== 'plain')) {
      for (const columns of [20, 80, 200]) {
        // Unlike `draw`, this fails if the facts cannot be drawn.
        design(name, style, watched(one, read), { ui: BARE, columns, at: 0, go: () => () => {} })
      }
    }
  }
  return [...read].sort()
}

// tests/test_dashboard.py checks that workq gives each of these fields. Those of a look with a
// description come from it, and those of `overview` are the ones that it reads.
test('fields.ts lists the fields of each description and those that the overview reads', async () => {
  const made = Object.fromEntries(LOOKED.map(name => [name, LOOKS[name] ? fieldsOf(LOOKS[name]!) : readBy(name)]))
  if (JSON.stringify(made) !== JSON.stringify(fields)) {
    throw new Error(`fields.ts should be:\n${JSON.stringify(made, null, 2)}`)
  }
})

test('every archetype that fits a look draws it, and reads only the fields of its description', async () => {
  for (const name of Object.keys(LOOKS)) {
    const known = fieldsOf(LOOKS[name]!)
    expect(readBy(name).filter(path => !known.includes(path))).toEqual([])
  }
})

test('a text is left out if a field has nothing or a condition is not met', () => {
  const record = { name: 'ann', none: null, zero: 0, no: false, empty: [], names: ['a', 'b'], deep: [{ n: 1 }], odd: { a: 1 } }
  const say = (text: string | string[]) => textOf(text, { facts: { top: 'T', by: { k: 5 } }, record, name: 'k' }, 0)
  const SAID: [string | string[], string][] = [
    ['by {name}', 'by ann'], ['by {none}', ''], ['by {none.deeper}', ''], ['{zero} done', '0 done'], ['{no}', 'no'],
    ['{zero?}{zero} done', ''], ['{empty?}some', ''], ['{empty!}none', 'none'], ['{names}', 'a, b'],
    ['{name=ann}yes', 'yes'], ['{name!=ann}yes', ''], ['{no=false}denied', 'denied'], ['{none=false}denied', ''],
    ['{deep[0].n}', '1'], ['{^top} {*} {^by.*}', 'T k 5'], [['{none}', '{name}', 'other'], 'ann'],
  ]
  for (const [text, said] of SAID) expect([text, say(text)]).toEqual([text, said])
  expect(() => say('{odd}')).toThrow('odd is not a text')
})

test('a long list ends with how many more there are', async ($, on) => {
  const it = world(on)
  await start($)
  it.answer = () => ok(JSON.stringify({ tasks: Array(43).fill({ text: 'Do it.' }) }))
  expect(await shown($, it, 'show')).toContain('and 3 more: workq show')
})

test('a choice is kept, also one from an earlier version, and one that is unknown is the design', async ($, on) => {
  const it = world(on, { styles: { summary: 'cards', status: 'nonsense', show: 'designed' } })
  await start($)
  expect(await shown($, it, 'summary')).toContain('6 finished')
  expect(await shown($, it, 'status')).toContain('Awaiting review')
  expect(await shown($, it, 'show')).toContain('bob · #6')
})

test('facts that are not as expected are shown plainly', async ($, on) => {
  const it = world(on)
  await start($)
  it.answer = () => ok(JSON.stringify({ tasks: [{ text: { odd: 1 }, state: 5 }], people: 3, groups: [null] }))
  for (const name of Object.keys(FACTS)) await shown($, it, name)
  it.answer = () => ok('[]')
  for (const name of Object.keys(FACTS)) await shown($, it, name)
})

test('a look without data shows the text it prints', async ($, on) => {
  const it = world(on)
  await start($)
  expect(await shown($, it, 'ancient')).toContain('ancient says\n  this')
  expect(it.ran.at(-1)).toBe('workq ancient')
})

test('a click leads from one look to another, and the rest are behind more', async ($, on) => {
  const it = world(on)
  await start($)
  await workq($)
  await it.clock.advance(1500)
  const ui = await $.ui.mount({ ...pane(), surface: 'terminal' })
  expect((await buttons(ui)).slice(0, 4)).toEqual(['[overview]', 'status', 'worker', 'more ›'])
  await ui.press({ key: 'open who from At work' })
  await it.clock.advance(1500)
  expect(await texts(ui)).toContain('@ann-login')
  expect((await buttons(ui)).slice(0, 5)).toEqual(['overview', 'status', 'worker', '[who]', 'more ›'])
  await ui.press({ key: 'more' })
  await it.clock.advance(1500)
  await ui.press({ key: 'command prices' })
  expect((await buttons(ui)).includes('[prices]')).toBe(true)
  expect(await ui.find({ key: 'command danger' })).toBe(undefined)
  await ui.unmount()
})

test('a look runs at most once a minute, and nothing runs while the pane is closed', async ($, on) => {
  const it = world(on)
  const times: number[] = []
  it.answer = name => { times.push(it.clock.now()); return ok(JSON.stringify(FACTS[name])) }
  await start($)
  await workq($)
  for (let again = 0; again < 5; again++) { await it.clock.advance(5000); await workq($) }
  await it.clock.advance(300_000)
  expect(times.length).toBeGreaterThan(3)
  expect(times.slice(1).every((time, n) => time - times[n]! >= 60_000)).toBe(true)
  it.isShown = false
  it.ran.length = 0
  await it.clock.advance(300_000)
  expect(it.ran).toEqual([])
})

test('a look that fails keeps the last facts, with the error and their age', async ($, on) => {
  const it = world(on)
  await start($)
  await shown($, it)
  it.answer = () => ({ exitCode: 1, stdout: '', stderr: 'gh is not logged in\n' })
  await it.clock.advance(180_000)
  const ui = await $.ui.mount({ ...pane(), surface: 'terminal' })
  const all = await texts(ui)
  for (const part of ['! gh is not logged in', 'from 3m ago', 'Sprint spring']) expect(all).toContain(part)
  it.answer = () => null
  await it.clock.advance(61_000)
  expect(await texts(ui)).toContain('no such program')
  await ui.unmount()
})

test('a slow look does not hold up the next one', async ($, on) => {
  const it = world(on)
  await start($)
  it.answer = name => name === 'overview' ? new Promise(() => {}) : ok(JSON.stringify(FACTS[name]))
  await workq($)
  await it.clock.advance(1500)
  expect(await shown($, it, 'who')).toContain('@ann-login')
})

test('a workq that cannot be used is an error that says why', async ($, on) => {
  const it = world(on, { format: 2 })
  await start($)
  expect(await shown($, it)).toMatch(/workq commands --json.*reads format 1, not 2/)
  await it.clock.advance(120_000)
  expect(it.ran).toEqual(['workq commands --json'])
})

test('a workq without looks is too old', async ($, on) => {
  const it = world(on, { commands: [{ name: 'status', help: 'x' }] })
  await start($)
  expect(await shown($, it)).toContain('too old: update it')
})

test('a look that does not exist is refused, with those that do', async ($, on) => {
  world(on)
  await start($)
  const { text } = await workq($, 'nonsense')
  expect(text).toMatch(/no look named nonsense.*overview, status/)
})

test('characters that could fool a reader are written out', async ($, on) => {
  const it = world(on)
  await start($)
  it.answer = () => ok(JSON.stringify({ holds: [{ text: 'a\u202eb\u001b[31mc', for: 'bob', expires_at: '' }] }))
  const all = await shown($, it, 'hold')
  expect(all).toContain('a\\u202eb\\u001b[31mc')
})

test('workq can be run in another way', { options: { workq: '"/my tools/python" -m workq' } },
  async ($, on) => {
    const it = world(on)
    await start($)
    await shown($, it)
    expect(it.ran).toEqual(
      ['/my tools/python -m workq commands --json', '/my tools/python -m workq overview --json'])
  })
