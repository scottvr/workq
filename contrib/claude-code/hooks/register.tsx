// A pane that shows what workq prints. What the queue means, which commands to look at and in which
// order is for `workq commands --json` to say, so no other command is named here.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Look, Section, View } from '../types'

const PANE = 'workq'
const FORMAT = 1
const MINUTE = 60_000

type Choices = Record<string, boolean>

const view = atom({ plugin: 'workq-pane', key: 'view' } as const,
  { all: false, sections: [], error: '' } as View, { shape: 'view-1' })
const looks = atom({ plugin: 'workq-pane', key: 'looks' } as const,
  {} as Record<string, Look>, { shape: 'looks-1' })
const choices = atom({ plugin: 'workq-pane', key: 'choices' } as const,
  {} as Choices, { shape: 'choices-1' })

const isOpen = (section: Section, chosen: Choices) => chosen[section.name] ?? section.first
const shown = ({ all, sections }: View) => sections.filter(section => all || section.first)

let workq: readonly string[] = ['workq']
let isLooking = false

function run($: EngineInterface, args: readonly string[]) {
  // Without the variable, Python writes to a pipe in the code page of Windows.
  return $.process.run([...workq, ...args], { timeoutMs: 50_000, env: { PYTHONIOENCODING: 'utf-8' } })
}

async function readCommands($: EngineInterface): Promise<Pick<View, 'sections' | 'error'>> {
  try {
    const { exitCode, stdout, stderr } = await run($, ['commands', '--json'])
    if (exitCode !== 0) throw new Error(stderr.trim() || `exit code ${exitCode}`)
    const { format, commands } = JSON.parse(stdout)
    if (format !== FORMAT) throw new Error(`this pane reads format ${FORMAT}, not ${format}`)
    const looked = commands.filter((one: any) => Array.isArray(one.glance))
    if (!looked.length) throw new Error('no command has a glance, so this workq may be too old')
    const first = looked.filter((one: any) => one.overview != null)
      .sort((a: any, b: any) => a.overview - b.overview)
    const others = looked.filter((one: any) => one.overview == null)
    const sections = [...first, ...others].map(({ name, glance, overview }: any) =>
      ({ name, glance, line: ['workq', name, ...glance].join(' '), first: overview != null }))
    return { sections, error: '' }
  } catch (error) {
    return { sections: [], error: `workq commands --json\n${(error as Error).message}` }
  }
}

// The only place that looks: one command after another, and only what the pane shows open.
async function lookAtWhatIsDue($: EngineInterface) {
  if (isLooking) return
  isLooking = true
  try {
    for (const { line } of shown(await read($, view))) {
      if (!(await $.ui.panes()).some(pane => pane.id === PANE && pane.isShown)) return
      // Read again, because the last look took a while and somebody may have clicked.
      const section = shown(await read($, view)).find(one => one.line === line)
      if (!section || !isOpen(section, await read($, choices))) continue
      const started = await $.clock.now()
      const last = (await read($, looks))[line]
      if (last && started - last.started < MINUTE) continue
      await update($, looks, all => ({ ...all, [line]: { at: 0, text: '', ...last, started } }))
      const text = await run($, [section.name, ...section.glance]).then(
        ({ exitCode, stdout, stderr }) =>
          (stdout + stderr).trimEnd() || (exitCode ? `exit code ${exitCode}` : ''),
        error => String(error?.message ?? error))
      await update($, looks, all => ({ ...all, [line]: { started, at: started, text } }))
    }
  } finally {
    isLooking = false
  }
}

async function toggle($: EngineInterface, section: Section) {
  const now = await update($, choices, all => ({ ...all, [section.name]: !isOpen(section, all) }))
  const kept = (await $.store.get('choices') ?? {}) as Choices
  await $.store.set('choices', { ...kept, [section.name]: now[section.name] })
}

export const register: Register = (on, options) => {
  workq = (String(options.workq).match(/"[^"]+"|\S+/g) ?? ['workq']).map(part => part.replace(/"/g, ''))

  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'workq', description: 'Show the workq queue in a pane', argumentHint: '[--all]',
    })
    $.clock.every(1000, () => void lookAtWhatIsDue($))
    return next(e)
  })

  on('command.run', { command: 'workq' }, async ($, e) => {
    const args = e.args.trim()
    if (args !== '' && args !== '--all') return { text: 'Usage: /workq [--all]' }
    const kept = (await $.store.get('choices') ?? {}) as Choices
    await update($, choices, () => kept)
    const found = await readCommands($)
    await update($, view, () => ({ all: args === '--all', ...found }))
    const opened = await $.ui.open({ id: PANE, title: 'workq' })
    return { text: opened.isPlaced ? 'The workq pane is open.' : `No pane: ${opened.reason}` }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const now = await read($, view)
    const seen = await read($, looks)
    const chosen = await read($, choices)
    const printed = (text: string) => text.split(/\r?\n/).map(line =>
      <Text mono wrap="truncate-end" maxLines={1}>{line || ' '}</Text>)

    return (
      <Box flexDirection="column">
        {now.error && printed(now.error)}
        {shown(now).map(section => {
          const open = isOpen(section, chosen)
          const look = seen[section.line]
          return (
            <Box flexDirection="column" marginBottom={open ? 1 : 0}>
              <Button key={section.name} plain onPress={() => toggle($, section)}>
                {`${open ? '▾' : '▸'} ${section.line}`}
              </Button>
              {open && <Text dimColor>
                {look?.at ? new Date(look.at).toTimeString().slice(0, 8) : 'looking'}
              </Text>}
              {open && look?.at ? printed(look.text) : null}
            </Box>
          )
        })}
      </Box>
    )
  })
}
