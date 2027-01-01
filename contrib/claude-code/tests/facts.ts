// What each look of workq says about a made-up project, and a look that the dashboard does not know.
const PARSER = '(parser) Read dates. Why: people write them. Done when: tests pass.'
const LEXER = '(lexer) Split words.'
const COUNTS = { available: 0, waiting: 0, claimed: 1, 'awaiting review': 1, paused: 0, blocked: 0, finished: 2 }

export const FACTS: Record<string, any> = {
  overview: {
    checked_at: '2027-01-01T12:00:00Z', target: 'sprint/spring',
    sprint: { open: 'sprint/spring', closing: null, tasks: COUNTS },
    waiting_for_lead: [
      { kind: 'review', text: 'checks passed: (parser) Read dates.', command: 'workq review 7', pr: 7, checks: 'passed' },
      { kind: 'review', text: 'checks failed: (docs) Write a guide.', command: 'workq review 9', pr: 9, checks: 'failed' },
      { kind: 'advice', text: 'Update the sprint.', command: null, checks: null }],
    working: [
      { worker: 'ann', task: 'wq-1', text: PARSER, state: 'changes requested', since: '2027-01-01T10:00:00Z', minutes: 120, expired: false, pr: 7 },
      { worker: 'bob', task: 'wq-2', text: '(docs) Write a guide.', state: 'working', since: '2027-01-01T06:00:00Z', minutes: 360, expired: true, pr: null }],
    events: [
      { at: '2027-01-01T11:00:00Z', event: 'submitted', task: 'wq-1', pr: 7, worker: 'ann', message: 'x', text: PARSER },
      { at: '2027-01-01T10:00:00Z', event: 'merged', task: null, pr: 6, worker: null, message: 'workq/wq-3/at-1', text: LEXER }],
    problems: 1, missing: [], github_error: null,
  },
  status: {
    target: 'sprint/spring', github_error: null, problems: ['line 9 is odd'], tasks: [
      { state: 'awaiting review', text: PARSER, steps: 3, steps_done: 1, changes_requested: 'Please.', on_offer_since: '2027-01-01T11:00:00Z', claim: { worker: 'ann', pr: 7 } },
      { state: 'claimed', text: LEXER, steps: 0, claim: { worker: 'bob', expires_at: '2027-01-01T12:30:00Z' } },
      { state: 'available', text: '(docs) Write a guide.', steps: 0, claim: null, reason: null },
      { state: 'waiting', text: '(release) Ship it.', steps: 0, claim: null, reason: 'waits for (parser)' }],
  },
  who: { github_error: null, people: [
    { worker: 'ann', login: 'ann-login', last: { event: 'claimed', at: '2027-01-01T11:30:00Z' }, holds: [{ state: 'working', task: 'wq-1', text: PARSER }] },
    { worker: 'bob', login: null, last: { event: 'submitted', at: '2027-01-01T09:00:00Z', pr: 5, task: 'wq-3' }, holds: [] }] },
  sprint: {
    target: 'sprint/spring', open: { branch: 'sprint/spring', opened_at: '2027-01-01T08:00:00Z', pull_requests: [], tasks: COUNTS },
    closing: null, delivering: [{ branch: 'sprint/autumn', pull_requests: [{ number: 3, state: 'open' }] }],
    advice: ['update from main'], past: [{ branch: 'sprint/winter', opened_at: '2026-12-01T08:00:00Z', pull_requests: [{ number: 2, state: 'merged' }] }], github_error: null,
  },
  show: { github_error: null, tasks: [{ task: 'wq-3', text: LEXER, pr: 6, worker: 'bob', merged_at: '2027-01-01T10:00:00Z' }] },
  summary: { by: 'worker', model_note: null, github_error: null, groups: [
    { worker: 'ann', finished: 6, rejected: 1, expired: 0, accepted_without_changes: 4, median_claim_to_submission_seconds: 3900 },
    { worker: 'bob', finished: 0, rejected: 0, expired: 2, accepted_without_changes: 0, median_claim_to_submission_seconds: null }] },
  propose: { proposals: [{ number: 8, kind: 'idea', title: '[workq-proposal 1a2b] Faster tests', author: 'carl', may_write: false }] },
  hold: { holds: [{ task: null, text: '(docs) Write a guide.', for: 'bob', expires_at: '2027-01-02T10:00:00Z' }] },
  worker: { tasks_per_day: 3, hours: '08:00-18:00', minutes_per_task: 120, runs_today: [{ task: 'wq-1' }], running: [{ started: '2027-01-01T11:00:00+00:00', task: 'wq-2', worker: 'bob', repo: '/home/bob/calendar' }], workers: [{ worker: 'ann', repo: '/home/ann/calendar', state: 'waits-for-limit', until: '2027-01-02T08:00:00+00:00' }], next_run: { may_start_now: false, reason: 'outside the hours', when: '2027-01-02T08:00:00Z' } },
  settings: {
    repo: { branch: 'main', path: '.workq/settings.toml', present: true }, operator: { path: '/home/ann/settings.toml', present: false },
    settings: { chat: { main: { protocol: 'irc', channel: '#room', use: 'announce' } } }, chat: { main: { allowed: true } },
    worker: { allowed: true, settings: { tasks_per_day: 3, hours: '08:00-18:00' } }, warnings: ['a typo'], errors: [], takeover_after: 12, lead: { logins: ['ann-login'], login: 'ann-login', you: true, problem: null },
  },
  'check-setup': { ok: false, checks: [{ name: 'git', status: 'ok', detail: 'git 2.50', fix: null }, { name: 'gh-login', status: 'failed', detail: 'not logged in', fix: 'gh auth login' }, { name: 'write-access', status: 'skipped', detail: 'needs gh-login', fix: null }] },
  prices: { unit: 'USD per million tokens', lifetime_days: 30, providers: [{ provider: 'acme', models: [
    { model: 'big-1', tiers: [{ over_tokens: 0, rates: { input: '4', output: '20' } }], expires: '2027-01-28', expired: false },
    { model: 'odd-1', tiers: [{ over_tokens: 0, rates: { input: '1' } }, { over_tokens: 9, rates: { input: '2' } }], expires: '2027-01-28', expired: false },
    { model: 'small-1', tiers: [{ over_tokens: 0, rates: { input: '0.1' } }], expires: '2026-12-01', expired: true }] }] },
  ledger: { total_usd: '0.5', reservations: [{ id: 2, bound_usd: '0.5', provider: 'acme', reserved_at: '2026-12-29T21:25:18Z', task: 'wq-1' }] },
  commands: { version: '9.9', commands: [] },
  future: { count: 'three', good: true, nothing: null, rows: [{ left: 'L1', right: 'R1' }, { left: 'L2', right: 'R2' }], deep: { a: { b: { c: { d: [1, 2] } } } } },
}

// The same looks in special cases, in which the designs read other fields.
export const SPECIAL: Record<string, any> = {
  overview: {
    sprint: { open: null, closing: 'sprint/spring', tasks: COUNTS }, waiting_for_lead: [], working: [], problems: 0,
    missing: ['issues'], github_error: 'not logged in',
    events: [{ at: '2027-01-01T11:00:00Z', event: 'changed', task: null, pr: null, worker: null, message: 'Open a sprint', text: null }],
  },
  who: { github_error: null, people: [
    { worker: null, name: 'Ann', login: null, last: { event: 'changed', at: '2027-01-01T11:30:00Z', message: 'Open a sprint' }, holds: [] },
    { worker: 'bob', last: { event: 'claimed', at: '2027-01-01T11:30:00Z', task: 'wq-1' }, holds: [{ state: 'working', text: null, task: 'wq-1' }] }] },
  sprint: { target: 'main', open: null, closing: { branch: 'sprint/spring' }, delivering: [], advice: [], past: [], github_error: null },
  settings: { repo: {}, operator: {}, settings: { chat: {} }, chat: {}, worker: null, warnings: [], errors: ['wrong'], takeover_after: null,
    lead: { logins: ['ann'], login: 'bob', you: false, problem: 'not logged in' } },
}
