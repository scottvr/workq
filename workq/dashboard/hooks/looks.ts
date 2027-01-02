// What each look of workq shows, as a description. To try another look for a view, change the word in
// `as`. describe.ts reads the descriptions, and views.tsx draws them.
//
// A text can have fields of the record that it is about, in braces:
//   {claim.worker}    what that field says. Without it, the whole text is left out
//   {expires_at:day}  the same, written by one of the FORMATS in describe.ts
//   {reason?} {reason!} {state=claimed} {state!=claimed}
//                     shows nothing, but leaves out the text unless the field has something, has
//                     nothing, is that, or is not that
//   {^target}         a field of all the facts, not of the record
//   {*}               the name of the record, where `from` ends with `.*`
// A list of texts means the first one that is not left out.

/**
 * board: things grouped by state. cards: a title with a line of details. bars: one value compared.
 * checklist: a mark, a name and a detail. table: a column for each of them.
 */
export type Archetype = 'board' | 'cards' | 'bars' | 'checklist' | 'table'
export type Text = string | string[]
/** What `says` makes of each record in a list. */
export type Each = { each: string; says: Text }

export type Part = {
  as?: Archetype
  /** The heading, and what it says behind it if there is nothing to show. */
  name?: Text
  empty?: Text
  /** Do not say how many there are, where the heading would give that number another meaning. */
  uncounted?: true
  /** The look that the heading leads to. */
  to?: string
  /** Leave out the whole part if there is nothing to show. */
  optional?: true
  /** One such part for each record of this list. The other fields of the part are about that record. */
  each?: string
  /** `tasks[]` is a list, `chat.*` has a name for each record, and `lead` is one. Without it, all the facts. */
  from?: string
  title?: Text
  /** One of the MARKS in views.tsx. */
  state?: Text
  /** A number, and what it is out of. Without `of`, bars compare it with the highest one. */
  value?: Text
  of?: Text
  /** By the name of their column in a table. Those in `aside` stand on the line of the title. */
  details?: Record<string, Text | Each>
  aside?: Record<string, Text>
  /** The next step for a person. */
  command?: Text
  /** The look that the title opens, if there is one. */
  open?: Text
  /** Instead of records: how many tasks are in which state. */
  counts?: string
  /** The most records to show. */
  limit?: number
}
/** A look with several parts has them in `parts`, and each is drawn as the look, unless it says how. */
export type Described = Part & { as: Archetype; warn?: string[]; parts?: Part[] }

const PULLS: Each = { each: 'pull_requests[]', says: 'PR {number} {state}' }
const PAST = { title: '{branch:sprint}', state: 'finished', details: { 'pull requests': PULLS, opened: '{opened_at:date}' } }

export const LOOKS: Record<string, Described> = {
  status: {
    as: 'board', warn: ['github_error', 'problems'], from: 'tasks[]', empty: 'no open tasks on {target}',
    title: '{text:title}', state: '{state}', value: ['{steps?}{steps_done}', '{steps?}?'], of: '{steps?}{steps}',
    details: {
      worker: '{state!=available}{claim.worker}',
      pr: '{state!=available}PR {claim.pr}',
      changes: '{state!=available}{claim?}{changes_requested?}changes requested',
      offer: '{state!=available}{claim?}on offer since {on_offer_since:day}',
      lease: '{state=claimed}lease until {claim.expires_at:time} UTC',
      why: ['{state=available}{reason}', '{claim!}{reason}', '{state=available}free for anyone'],
    },
  },
  who: {
    as: 'cards', warn: ['github_error'], name: 'In the last 24 hours', from: 'people[]', empty: 'nobody',
    title: ['{worker}', '{name}'], state: ['{holds?}at work', 'idle'],
    aside: { login: '@{login}', last: '{last.at:ago}' },
    details: {
      did: ['{holds!}{last.event:act} PR {last.pr}', '{holds!}{last.event:act} {last.task}', '{holds!}{last.message:title}'],
      holds: { each: 'holds[]', says: ['{state:act}: {text:title}', '{state:act}: {task}'] },
    },
  },
  sprint: {
    as: 'checklist', warn: ['github_error', 'advice'], parts: [
      { name: ['{open.branch:sprint}', 'Open sprint'], counts: 'open.tasks', to: 'status', empty: ['none, new work goes to {target}', 'none'] },
      { name: 'Closing', from: 'closing', optional: true, title: '{branch:sprint}', state: 'closing' },
      { name: 'Waiting to be merged', from: 'delivering[]', optional: true, ...PAST },
      { name: 'Past sprints', from: 'past[]', empty: 'none', ...PAST },
    ],
  },
  show: {
    as: 'checklist', warn: ['github_error'], name: 'Finished tasks', from: 'tasks[]', empty: 'none yet', limit: 40,
    title: '{text:title}', state: 'finished', details: { worker: '{worker}', pr: '#{pr}', merged: '{merged_at:date}' },
  },
  summary: {
    as: 'bars', warn: ['github_error', 'model_note'], name: 'Finished tasks by worker', uncounted: true, from: 'groups[]', empty: 'nobody yet',
    title: ['{worker}', 'unknown'], value: '{finished}',
    details: {
      accepted: '{accepted_without_changes} without changes', rejected: '{rejected?}{rejected} rejected',
      expired: '{expired?}{expired} expired', median: 'median {median_claim_to_submission_seconds:seconds}',
    },
  },
  propose: {
    as: 'cards', name: 'Open proposals', from: 'proposals[]', empty: 'none', title: '#{number} {title:proposal}',
    aside: { kind: '{kind}' }, command: 'workq propose --show {number}',
    details: {
      author: 'by {author}',
      access: ['{may_write?}has write access', '{may_write=false}no write access', 'write access unknown'],
    },
  },
  hold: {
    as: 'cards', name: 'Held tasks', from: 'holds[]', empty: 'none', title: '{text:title}', state: 'held',
    details: { worker: 'for {for}', until: 'until {expires_at:day} UTC' },
  },
  worker: {
    as: 'checklist', parts: [
      { name: 'Workers up on this computer', from: 'workers[]', empty: 'none', title: '{worker}', state: '{state:act}',
        details: { now: ['{state:act} until {until:day}', '{state:act}'], repo: '{repo}' } },
      { name: 'Agents running', from: 'running[]', empty: 'none', title: '{worker}', state: 'runs agent',
        details: { task: '{task}', since: 'since {started:day}' } },
      { name: 'Today', as: 'bars', title: 'tasks', value: '{runs_today:count}', of: '{tasks_per_day}' },
      { name: 'Next task', as: 'cards', state: ['{next_run.may_start_now?}yes', 'paused'],
        title: ['{next_run.may_start_now?}may start now', '{next_run.reason}'],
        details: { next: 'next: {next_run.when:day}', hours: 'hours {hours}', most: 'at most {minutes_per_task} minutes for a task' } },
    ],
  },
  settings: {
    as: 'checklist', warn: ['errors', 'warnings', 'lead.problem'], parts: [
      { name: 'Lead', from: 'lead', empty: 'no list, so anybody with write access can run its commands', state: '{you}',
        title: ['{you?}you are a lead, as @{login}', 'you are not a lead; {logins}', 'you are not a lead'] },
      { name: 'Chat', from: 'settings.chat.*', empty: 'none', state: '{^chat.*.allowed}',
        title: ['{*}: {protocol} {channel}', '{*}: {protocol}'],
        details: { use: '{use}', allowed: ['{^chat.*.allowed?}allowed here', 'not allowed here'] } },
      { name: 'Worker', from: 'worker', empty: 'not set up on this computer', state: '{allowed}',
        title: ['{allowed?}{settings.tasks_per_day:tasks} a day, {settings.hours}', 'no command to run'] },
      { name: 'Takeover', empty: 'nothing is offered', state: 'yes',
        title: 'on offer after {takeover_after} hours without an answer' },
      { name: 'Settings of the repo', from: 'repo', state: '{present}', title: '{path} on {branch}' },
      { name: 'Your own settings', from: 'operator', state: '{present}', title: '{path}' },
    ],
  },
  'check-setup': {
    as: 'checklist', name: ['{ok?}Everything is set up', 'Something is missing'], uncounted: true,
    from: 'checks[]', empty: 'no checks', title: '{name}', state: '{status}', details: { detail: '{detail}' }, command: '{fix}',
  },
  prices: {
    as: 'table', each: 'providers[]', name: '{provider} ({^unit})', from: 'models[]', empty: 'none', title: '{model}',
    details: {
      input: '{tiers[0].rates.input}', output: '{tiers[0].rates.output}', expires: ['{expired?}EXPIRED', '{expires}'],
    },
  },
  ledger: {
    as: 'table', name: 'Reserved: ${total_usd}', from: 'reservations[]', empty: 'nothing is reserved',
    title: ['{task}', '{id}'], value: '{bound_usd}', details: { id: '{id}', provider: '{provider}', reserved: '{reserved_at:day}' },
  },
  // `listing` in describe.ts makes these records from the commands and their actions.
  commands: {
    as: 'checklist', name: 'workq {version}', from: 'commands[]', title: '{name}', open: '{open}',
    details: { leads: '{leads}', help: '{help}' },
  },
}
