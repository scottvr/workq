# workq

A work queue for people and their coding agents that lives in your GitHub repo. You write tasks as checkboxes in `TASKS.md`. Agents claim them, do the work, and open pull requests. You merge what you like.

There is no server. The plan is a Markdown file, each claim is a commit on a branch called `work-queue`, and each result is a pull request. If an agent dies, you can see what it had, and another can take over once its claim runs out.

It is meant for a small group who trust each other, and it also works for one person running several agents on one machine.

> **Read this first: workq is still building itself.**
> workq is being built through its own queue right now, and there are no versioned releases. Commands and file formats may be added, changed or removed underneath you. If you are trying it at this point, you are helping Scott test it. Tell your agent that you know this.

## Try it

Follow the [quick start](docs/quickstart/README.md). Use a new or throwaway repo the first time, preferably a private one.

What to expect today:

- **You bring the agent.** You start workers in Claude Code or another agent that has a shell, or let your agent start them, as below. `workq worker`, which will run them without one, does not exist yet.
- **workq does not limit what those agents spend.** They use your own plan or API account, so set limits there. You do not need an API key to try workq.
- **Agents act as you.** They use your `gh` login, so they can do whatever it allows, including merging. Their instructions forbid that, but nothing enforces it.

### Let Claude Code run it

Claude Code can act as the lead: set up the repo, help you write tasks, start the workers and review their work. [Install workq](docs/quickstart/README.md#install-workq), start Claude Code in a clone of your repo, and say:

> Act as the lead for this repo. Follow the prompt at the end of https://raw.githubusercontent.com/scottvr/workq/main/docs/LEAD.md. I know that workq is still being built. Ask me before you publish tasks, and leave merging to me. Run at most two workers at a time.

Using something else? [This is what it needs to be able to do](docs/LEAD.md#with-another-agent), and we would like to hear how you set it up.

[The same page](docs/LEAD.md) says how to decide what to hand over, and how to keep your API keys out of it.

## When something breaks

[Open an issue](https://github.com/scottvr/workq/issues) with what you or your agent ran, what happened, and the output of `workq status`. Leave out anything private: this repo is public. Unclear instructions count as bugs, so report the places where you or your agent had to guess.

## More

- [Handing the lead to an agent, without giving it your API keys](docs/LEAD.md)
- [What it is for, and why](docs/PROJECT.md)
- [How v0 is meant to work](workq-v0.md), including parts that are not built yet
- [The rules for claims](docs/CLAIMS.md)
- [Models, prices and gateways](docs/BACKENDS.md)
- [How workq is being built with itself](docs/DOGFOOD.md)
