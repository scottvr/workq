// Run with `claude plugin test contrib/claude-code`. It makes no model call and runs no workq.
import { expect, mock, test } from 'claude-code/testing'

import { FACTS } from './facts'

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

/** Stand in for Claude Code and workq. `ran` is every command that the dashboard ran. */
function world(on: any, { commands = COMMANDS, format = 1 }: any = {}) {
  const clock = mock.clock(on, { now: Date.parse('2027-01-01T12:00:00Z') })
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
  who: ['ann', '@ann-login', 'working: (parser) Read dates.', 'submitted PR 5: (lexer) Split words.'],
  sprint: ['spring', '2 of 4 done', 'Waiting to be merged', 'PR 3 open', 'winter', 'update from main'],
  show: ['Finished tasks', '(lexer) Split words.', 'bob', '#6', '01-01'],
  summary: ['Finished tasks by worker', 'ann', '4 without changes', '1 rejected', 'median 1h 5m'],
  propose: ['#8', 'Faster tests', 'no write access', 'workq propose --show 8'],
  hold: ['(docs) Write a guide.', 'for bob, until 2027-01-02 10:00 UTC'],
  worker: ['1 of 3 tasks', 'outside the hours', 'next: 2027-01-02 08:00'],
  settings: ['you are a lead, as @ann-login', 'main: irc #room', 'allowed here', 'on offer after 12 hours', 'a typo'],
  'check-setup': ['Something is missing', 'gh-login', 'not logged in', 'gh auth login'],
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
