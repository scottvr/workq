// Run with `claude plugin test contrib/claude-code`. It makes no model call and runs no workq.
import { expect, mock, test } from 'claude-code/testing'

const SURFACES = ['terminal', 'desktop', 'vscode', 'mobile'] as const
const PANE = {
  plugin: 'workq-pane', component: 'Pane', requestId: 'workq',
  props: {
    title: 'workq', isFocused: false, bodyColumns: 40, placement: 'dock',
    scroll: { offset: 0, bodyRows: 20 }, view: {},
  },
} as const

// Names that workq does not have, so that the pane cannot know them by heart.
const COMMANDS = [
  { name: 'zebra', glance: [], overview: null },
  { name: 'danger', glance: null, overview: null },
  { name: 'second', glance: ['--table', '--few'], overview: 2 },
  { name: 'first', glance: ['--brief'], overview: 1 },
]
const ok = (stdout: string) => ({ exitCode: 0, stdout, stderr: '' })

/** Stand in for Claude Code and workq. `ran` is every command that the pane ran. */
function world(on: any, { kept = {}, commands = COMMANDS, format = 1 }: any = {}) {
  const clock = mock.clock(on, { now: 1_000_000 })
  mock.store(on, { choices: kept })
  const it = { clock, ran: [] as string[], isShown: false, commands,
               answer: (line: string): any => ok(`${line} says\r\n\r\n  indented\r\n`) }
  on('command.register', () => ({ value: { command: 'workq' } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('ui.open', () => { it.isShown = true; return { value: { isPlaced: true } } })
  on('ui.panes', () => ({ value: it.isShown
    ? [{ id: 'workq', title: 'workq', isShown: true, isFocused: false, isPlaced: true }] : [] }))
  on('process.run', async (_: any, e: any) => {
    const line = e.argv.join(' ')
    expect(e.argv.at(0)).toMatch(/workq|python$/)
    it.ran.push(line)
    const said = line.endsWith('commands --json')
      ? ok(JSON.stringify({ format, commands: it.commands })) : await it.answer(line)
    return said ? { value: said } : { deny: 'no such program' }  // which rejects, as a real one does
  })
  return it
}
const start = ($: any) => $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
const workq = ($: any, args = '') => $.command.run({ command: 'workq', args })
const texts = async (ui: any) => (await ui.findAll({ type: 'Text' })).map((one: any) => one.text)
const headings = async (ui: any) => (await ui.findAll({ type: 'Button' })).map((one: any) => one.text)

test('nothing runs before /workq', async ($, on) => {
  const it = world(on)
  await start($)
  await it.clock.advance(180_000)
  expect(it.ran).toEqual([])
})

test('/workq shows the overview in its order, each open, as printed', async ($, on) => {
  const it = world(on)
  await start($)
  await workq($)
  await it.clock.advance(1000)
  expect(it.ran).toEqual(
    ['workq commands --json', 'workq first --brief', 'workq second --table --few'])
  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await headings(ui)).toEqual(['▾ workq first --brief', '▾ workq second --table --few'])
    const all = await texts(ui)
    expect(all[0]).toMatch(/^\d\d:\d\d:\d\d$/)
    expect(all.slice(1, 4)).toEqual(['workq first --brief says', ' ', '  indented'])
    await ui.unmount()
  }
})

test('/workq --all adds the others, closed, and never one without a glance', async ($, on) => {
  const it = world(on)
  await start($)
  await workq($, '--all')
  await it.clock.advance(120_000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await headings(ui)).toEqual(
    ['▾ workq first --brief', '▾ workq second --table --few', '▸ workq zebra'])
  expect(it.ran.some(line => /zebra|danger/.test(line))).toBe(false)
  await ui.unmount()
})

test('a click opens or closes, and the choice is kept', async ($, on) => {
  const it = world(on)
  await start($)
  await workq($, '--all')
  await it.clock.advance(1000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'zebra' })
  await ui.press({ key: 'first' })
  it.ran.length = 0
  await it.clock.advance(61_000)
  expect(it.ran.includes('workq zebra')).toBe(true)
  expect(it.ran.includes('workq first --brief')).toBe(false)
  await ui.unmount()

  await workq($, '--all')  // reads the choices from the store, as a new session does
  const again = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await headings(again)).toEqual(
    ['▸ workq first --brief', '▾ workq second --table --few', '▾ workq zebra'])
  await again.unmount()

  await workq($)  // zebra is open, but not part of what is shown now
  it.ran.length = 0
  await it.clock.advance(120_000)
  expect(it.ran.every(line => line === 'workq second --table --few')).toBe(true)
})

test('a choice from an earlier session holds', async ($, on) => {
  const it = world(on, { kept: { first: false } })
  await start($)
  await workq($)
  await it.clock.advance(5000)
  expect(it.ran).toEqual(['workq commands --json', 'workq second --table --few'])
})

test('each command runs at most once a minute, and not while the pane is closed', async ($, on) => {
  const it = world(on)
  const times: number[] = []
  it.answer = line => { if (line.includes('first')) times.push(it.clock.now()); return ok(line) }
  await start($)
  await workq($)
  await it.clock.advance(5000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  for (let press = 0; press < 4; press++) await ui.press({ key: 'first' })
  await ui.unmount()
  await workq($)
  await it.clock.advance(300_000)
  expect(times.length).toBeGreaterThan(3)
  expect(times.slice(1).every((time, n) => time - times[n]! >= 60_000)).toBe(true)
  it.isShown = false
  it.ran.length = 0
  await it.clock.advance(300_000)
  expect(it.ran).toEqual([])
})

test('an error takes the place of the old text', async ($, on) => {
  const it = world(on)
  await start($)
  await workq($)
  await it.clock.advance(1000)
  it.answer = line => {
    if (line.includes('second')) return null
    return { exitCode: 1, stdout: '', stderr: 'gh is not logged in\n' }
  }
  await it.clock.advance(61_000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const all = (await texts(ui)).join('\n')
  expect(all).toMatch(/gh is not logged in/)
  expect(all).toMatch(/no such program/)
  expect(all).not.toMatch(/says/)
  await ui.unmount()
})

test('a new command appears without an edit', async ($, on) => {
  const it = world(on)
  await start($)
  await workq($)
  it.commands = [...COMMANDS, { name: 'newest', glance: ['--now'], overview: 3 }]
  await workq($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await headings(ui)).at(-1)).toBe('▾ workq newest --now')
  await ui.unmount()
})

test('a list that cannot be read is an error, and nothing old stays', async ($, on) => {
  const it = world(on, { format: 2 })
  await start($)
  await workq($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await texts(ui)).join('\n')).toMatch(/workq commands --json\n.*format 1, not 2/)
  expect(await headings(ui)).toEqual([])
  await it.clock.advance(120_000)
  expect(it.ran).toEqual(['workq commands --json'])
  await ui.unmount()
})

test('workq can be run in another way', { options: { workq: '"/my tools/python" -m workq' } },
  async ($, on) => {
    const it = world(on)
    await start($)
    await workq($)
    await it.clock.advance(1000)
    expect(it.ran.slice(0, 2)).toEqual(
      ['/my tools/python -m workq commands --json', '/my tools/python -m workq first --brief'])
  })
