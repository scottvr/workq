# workq

## what?

workq lets a small group contribute agent time to a shared GitHub project. A maintainer writes down work worth doing. Each contributor decides which project to support, which agent to run, and how much of their own budget it may spend. The intended experience is that a maintainer can write a Markdown checkbox requirements list before bed, and wake up to a pull request they can evaluate and merge.

## why?

Having just released [colab-jobs](https://github.com/scottvr/colab-jobs) and a buddy expressing a desire to manage other people's agents, colab-jobs seemed a feasible worker model to start with: it records the purpose of a run, identifies the source commit, caps execution, retrieves results, and writes a cost ledger. What was missing was the coordination before the launcher: "Here's work the project wants. Am I willing to pay to do one of these? Did I win the claim?" That also means a friend's local model could participate under exactly the same protocol.

  Everyone was already working on the same project. The scarce resource was the person who had to parcel out tasks, remember who took what, and find something else for each agent to do when it finished.

A team can use Issues, Jira, or sprints to organize a substantial piece of work. For a task an agent might finish in ten minutes, the handoff can take a substantial fraction of those ten minutes. Here, the maintainer's job should be to decide what's worth doing and whether the result is any good. Picking the next available task, settling competing claims, and recognizing when a worker has disappeared are jobs for software. We don't want to add additional project management requirements and administrivia to either a human or an orchestration agent's responsibility.

Pooling tokens was one possible answer to the original question. The same patch might consume the same number of metered tokens whether a maintainer launches a job or a contributor does. The two arrangements still give different people authority to spend. workq pools **offers of work**. Each participant keeps their credentials, chooses the work their machine may accept, pays their own provider, and can stop contributing independently. The first adapter targets a metered API with bounded calls. Provider and plan terms govern each adapter. The same arrangement leaves room for someone to contribute a local model.

## how?

A maintainer adds a line to TASKS.md on the default branch:

```markdown
- [ ] Accept CRLF input. The LF and CRLF fixtures should produce identical records.
```

This is where v0 is heading. Today you start each agent yourself, and `workq worker`, which enforces the budget, is still to come. The [README](../README.md) says what works now.

A contributor allows their worker to spend up to $3 today and up to $0.75 on any one task. It polls the repo, wins the claim, and starts work from the recorded commit. A second worker sees the claim and moves on. Both contributors can close their terminals later and still find out what happened.

The reviewer gets the parser change, the fixture, the check results, and the edit from [ ] to [x] in one PR. The checkbox on the default branch changes when that PR lands. A benchmark or report can satisfy a task just as well as a patch. If the agent also discovers a problem with mixed line endings, it can propose a new unchecked box alongside the evidence. Merging the PR makes that follow-up available to the group.

## entirely within the github repo itself, at least for v0

Markdown already gives maintainers a task editor, reviewers a diff, and agents a format they can read and write. The checkbox indicates only one thing, has the project accepted work for this task? A coordination branch holds the shorter-lived facts about who owns an attempt, when its claim expires, and which PR awaits review. A fast-forward push resolves competing claims before the winner starts spending. A worker returning after an outage checks ownership before resuming.


GitHub supplies the shared state and the review workflow. Workers make outbound requests, so a contributor can participate from a laptop. Polling is sufficient for the first group. A future notification might wake a worker sooner, but the worker will still need a durable answer about ownership. Priorities, model requirements per task, Issues integration, and a hosted scheduler can wait for a real coordination problem that calls for one. v0 is [simple](../workq-v0.md).

The inheritance from colab-jobs is operational: give a job a purpose, bound its execution, capture the result, and retain a ledger. In workq the contributor's machine enforces the budget before each model call. The reviewer gets the evidence needed to accept the work. Credentials and private billing records stay with their owner. No credential sharing or weird hackery that might violate ToS required.

## The first deployment

workq is built through its own queue. Simulated workers began by following the claim protocol by hand, and use each command as it lands. The [dogfooding notes](DOGFOOD.md) cover that run, including a competing claim and a worker that disappears and returns. The release exercise then repeats it with `workq worker`, two independently configured workers, and real budgets. The question to record is how many times someone had to intervene between publishing a checkbox and reviewing its result, and why. Those interruptions will guide the next version.

The [v0 construction brief](../workq-v0.md) specifies the protocol, recovery cases, construction plan, and release exercise. [CLAIMS.md](CLAIMS.md) has the exact claim format, and the [quick start](quickstart/README.md) sets up another repo. [LEAD.md](LEAD.md) is for handing the maintainer's side to an agent. The [agent enlistment prompt](ENLIST.md) is the entry point for a contributor bringing an agent to a workq-enabled repo.
