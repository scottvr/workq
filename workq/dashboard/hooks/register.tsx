// A dashboard of what workq knows. Which commands to look at, in which order and how to get their
// facts is for `workq commands --json` to say. How they are drawn is in views.tsx.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Found, Look } from '../types'
import { forWorker, saysWho, span } from './describe'
import { clean, draw, styleOf, stylesOf } from './views'

const PANE = 'workq'
const FORMAT = 1
const MINUTE = 60_000
const NOTHING: Found = { started: 0, at: 0, facts: '', text: '', error: '' }

const looks = atom({ plugin: 'workq-pane', key: 'looks' } as const,
  { looks: [], error: '' } as { looks: Look[]; error: string }, { shape: 'looks-2' })
const found = atom({ plugin: 'workq-pane', key: 'found' } as const,
  {} as Record<string, Found>, { shape: 'found-1' })
const current = atom({ plugin: 'workq-pane', key: 'current' } as const, '' as string, { shape: 'current-1' })
// How the person has chosen to see a look. Later sessions keep it.
const styles = atom({ plugin: 'workq-pane', key: 'styles' } as const, {} as Record<string, string>, { shape: 'styles-2' })
// Whether the list of commands shows all of them or what a worker can use: what the person chose, which
// later sessions keep, and what to show without a choice.
type Audience = 'all' | 'worker'
const AUDIENCES: readonly Audience[] = ['all', 'worker']
const audience = atom({ plugin: 'workq-pane', key: 'audience' } as const,
  { chosen: '', usual: 'all' } as { chosen: Audience | ''; usual: Audience }, { shape: 'audience-1' })
const now = atom({ plugin: 'workq-pane', key: 'now' } as const, 0 as number, { shape: 'now-1' })

let workq: readonly string[] = ['workq']
const looking = new Set<string>()

function run($: EngineInterface, args: readonly string[]) {
  // Without the variable, Python writes to a pipe in the code page of Windows.
  return $.process.run([...workq, ...args], { timeoutMs: 50_000, env: { PYTHONIOENCODING: 'utf-8' } })
}

async function readLooks($: EngineInterface): Promise<{ looks: Look[]; error: string }> {
  try {
    const { exitCode, stdout, stderr } = await run($, ['commands', '--json'])
    if (exitCode !== 0) throw new Error(stderr.trim() || `exit code ${exitCode}`)
    const { format, commands } = clean(JSON.parse(stdout))
    if (format !== FORMAT) throw new Error(`this dashboard reads format ${FORMAT}, not ${format}`)
    const looked = commands.filter((one: any) => Array.isArray(one.glance))
    if (!looked.length) throw new Error('no command has a glance, so this workq is too old: update it')
    const place = (one: any) => one.overview ?? Infinity
    looked.sort((a: any, b: any) => place(a) === place(b) ? 0 : place(a) - place(b))
    return { error: '', looks: looked.map(({ name, help, glance, data, overview }: any) =>
      ({ name, help: help ?? '', glance, data: Array.isArray(data) ? data : null, first: overview != null })) }
  } catch (error) {
    return { looks: [], error: `The list of commands cannot be read, with \`${workq.join(' ')} commands --json\`: ${
      clean((error as Error)?.message ?? String(error))}` }
  }
}

/** What to show without a choice. Only somebody who is known not to be a lead is a worker. */
async function usualAudience($: EngineInterface): Promise<Audience> {
  try {
    const { lead } = JSON.parse((await run($, ['settings', '--json'])).stdout)
    return lead?.you === false ? 'worker' : 'all'
  } catch {
    return 'all'
  }
}

const isShown = async ($: EngineInterface) =>
  (await $.ui.panes()).some(pane => pane.id === PANE && pane.isShown)

/** Ask workq for the facts of the look on screen. What was found before stays if that fails. */
async function look($: EngineInterface) {
  const name = await read($, current)
  if (!name || looking.has(name)) return
  looking.add(name)
  try {
    if (!await isShown($)) return
    const started = await $.clock.now()
    if (started - await read($, now) >= 10_000) await update($, now, () => started)
    const one = (await read($, looks)).looks.find(each => each.name === name)
    if (!one) return
    const before = (await read($, found))[name] ?? NOTHING
    if (before.started && started - before.started < MINUTE) return
    await update($, found, all => ({ ...all, [name]: { ...before, started } }))
    const after = await run($, [name, ...(one.data ?? one.glance)]).then(
      ({ exitCode, stdout, stderr }): Found => {
        const error = exitCode ? stderr.trim() || (one.data && stdout.trim() ? '' : `exit code ${exitCode}`) : ''
        if (!one.data) {
          return stdout.trim() || !error ? { started, at: started, facts: '', text: clean(stdout.trimEnd()), error: clean(error) }
            : { ...before, started, error: clean(error) }
        }
        try {
          return { started, at: started, facts: JSON.stringify(clean(JSON.parse(stdout))), text: '', error: clean(error) }
        } catch {
          return { ...before, started, error: clean(error) || 'it did not answer with JSON' }
        }
      },
      (error): Found => ({ ...before, started, error: clean(String(error?.message ?? error)) }))
    // Before the list is shown, so that it does not change under the eyes of the person.
    if (name === 'commands' && after.facts && !(await read($, audience)).chosen && saysWho(JSON.parse(after.facts))) {
      const usual = await usualAudience($)
      await update($, audience, all => ({ ...all, usual }))
    }
    await update($, found, all => ({ ...all, [name]: after }))
    await update($, now, () => started)
  } finally {
    looking.delete(name)
  }
}

export const register: Register = (on, options) => {
  workq = (String(options.workq).match(/"[^"]+"|\S+/g) ?? ['workq']).map(part => part.replace(/"/g, ''))

  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'workq', description: 'Show how the project in this folder stands', argumentHint: '[LOOK]',
    })
    $.clock.every(1000, () => void look($))
    return next(e)
  })

  on('command.run', { command: 'workq' }, async ($, e) => {
    const list = await readLooks($)
    await update($, looks, () => list)
    const kept = await $.store.get('styles')
    await update($, styles, () => (kept && typeof kept === 'object' ? kept : {}) as Record<string, string>)
    const choice = await $.store.get('audience')
    await update($, audience, all => ({ ...all, chosen: AUDIENCES.find(one => one === choice) ?? '' }))
    const names = list.looks.map(one => one.name)
    const asked = e.args.trim()
    if (asked && names.length && !names.includes(asked)) {
      return { text: `There is no look named ${clean(asked)}. There are: ${names.join(', ')}` }
    }
    await update($, current, () => asked && names.includes(asked) ? asked : names[0] ?? '')
    const opened = await $.ui.open({ id: PANE, title: 'workq' })
    return { text: opened.isPlaced ? 'The workq dashboard is open.' : `No dashboard: ${opened.reason}` }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const ui = $.ui.resolve(e)
    const { Box, Button, Text } = ui
    const list = await read($, looks)
    const name = await read($, current)
    const seen = (await read($, found))[name] ?? NOTHING
    const time = await read($, now)
    const ways = stylesOf(name)
    const style = styleOf(name, (await read($, styles))[name])
    const restyle = async (to: string) => {
      const chosen = { ...await read($, styles), [name]: to }
      await update($, styles, () => chosen)
      await $.store.set('styles', chosen)
    }
    const facts = seen.facts ? JSON.parse(seen.facts) : undefined
    const hasAudiences = name === 'commands' && saysWho(facts)
    const { chosen, usual } = await read($, audience)
    const forWhom = chosen || usual
    const choose = async (to: Audience) => {
      await update($, audience, all => ({ ...all, chosen: to }))
      await $.store.set('audience', to)
    }
    const columns = Math.max(20, e.props.bodyColumns ?? 60)
    const go = (to: string) => to !== name && list.looks.some(one => one.name === to)
      ? () => void update($, current, () => to) : undefined
    const tab = (one: Look) => (
      <Button key={`tab ${one.name}`} plain dimColor={one.name !== name} onPress={go(one.name) ?? (() => {})}>
        {one.name === name ? `[${one.name}]` : ` ${one.name} `}
      </Button>
    )
    // The main looks and the one on screen. `commands` lists the others, so it stands for them.
    const hasMore = list.looks.some(one => one.name === 'commands')
    const tabs = list.looks.filter(one => one.first || one.name === name || !hasMore)
    const more = go('commands')
    const age = time - seen.at
    return (
      <Box flexDirection="column" width={columns}>
        {list.error && <Text color="error" wrap="wrap">{list.error}</Text>}
        <Box flexDirection="row" flexWrap="wrap">
          {tabs.map(tab)}
          {more && <Button key="more" plain dimColor onPress={more}>{' more ›'}</Button>}
        </Box>
        {!list.error && <Box flexDirection="row" flexWrap="wrap">
          <Box marginRight={2}><Text dimColor>{!seen.at ? seen.error ? 'nothing to show' : 'looking…'
            : age < MINUTE ? 'up to date' : `from ${span(age)} ago`}</Text></Box>
          {seen.facts && ways.length > 1 && ways.map(one => (
            <Button key={`style ${one}`} plain dimColor={one !== style} onPress={() => restyle(one)}>
              {one === style ? `[${one}]` : ` ${one} `}
            </Button>
          ))}
        </Box>}
        {hasAudiences && <Box flexDirection="row" flexWrap="wrap">
          {AUDIENCES.map(one => (
            <Button key={`audience ${one}`} plain dimColor={one !== forWhom} onPress={() => choose(one)}>
              {one === forWhom ? `[${one}]` : ` ${one} `}
            </Button>
          ))}
        </Box>}
        {seen.error && <Text color="warning" wrap="wrap" maxLines={4}>{`! ${seen.error}`}</Text>}
        <Text> </Text>
        {seen.facts ? draw(name, style, hasAudiences && forWhom === 'worker' ? forWorker(facts) : facts,
          { ui, columns, at: Math.max(time, seen.at), go })
          : seen.text ? seen.text.split('\n').map(one =>
            <Text mono wrap="truncate-end" maxLines={1}>{one || ' '}</Text>) : null}
      </Box>
    )
  })
}
