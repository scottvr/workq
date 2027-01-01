# Models, prices and gateways

How workq calls a model within your spending caps, for contributors. `workq worker` does not use this yet: it runs your own agent and counts no cost. For now, `workq check-backend` makes one small call so that you can compare what workq records with what you are charged.

Before each call, workq works out the most it could cost and reserves that in a ledger on your machine. Afterwards it settles the reservation at what the call did cost. If that is uncertain, the reservation stays open and counts in full until you settle it with `workq ledger`.

## Choose an endpoint

| `--provider` | endpoint | prices | key |
|---|---|---|---|
| `anthropic` | Anthropic | shipped with workq | `ANTHROPIC_API_KEY` |
| `openai` | OpenAI, unless `--base-url` says otherwise | shipped with workq | `OPENAI_API_KEY` |
| `bifrost` | your [Bifrost](https://github.com/maximhq/bifrost) gateway, at `--base-url` | the models you add from its catalog | the variable that `--key-env` names, if any |
| any other name | anything that speaks OpenAI's Chat Completions API, at `--base-url` | the ones you set by hand | the variable that `--key-env` names, if any |

A key is only ever read from an environment variable. It is sent over HTTPS, or to your own machine. Run these commands yourself, not through an agent. [LEAD.md](LEAD.md) says how to store a key so that an agent cannot read it.

**OpenAI:**

```sh
workq check-backend --provider openai --model gpt-6-luna --daily-usd 1 --per-task-usd 0.10
```

**A gateway.** Name the model as you would in a request to it:

```sh
workq prices add bifrost openai/gpt-6-luna
workq check-backend --provider bifrost --base-url http://localhost:8080/v1 \
  --model openai/gpt-6-luna --key-env BIFROST_KEY --daily-usd 1 --per-task-usd 0.10
```

Leave out `--key-env` if the gateway needs no key. For a Bifrost gateway with prices of its own, set them by hand but keep `--provider bifrost`, because that is how workq knows to ask it not to add tools.

**A free local model.** Give it a price of 0, and use the name that the server puts in its replies:

```sh
workq prices set local llama --input 0 --output 0
workq check-backend --provider local --base-url http://localhost:11434/v1 \
  --model llama --daily-usd 1 --per-task-usd 0.10
```

## Prices

`workq prices` shows the table, in USD per million tokens. Prices expire 30 days after they were checked. `workq prices refresh` checks them again: an increase applies at once, and a decrease when you confirm it.

- **From a catalog.** Bifrost's has thousands of models, so workq keeps only those you add. It refuses an entry with a kind of price or a note about money that it does not know, and says which. Set that price by hand if you know what you pay.
- **By hand.** `workq prices set PROVIDER MODEL --input USD --output USD` is for a gateway with prices of its own, or to replace a published price. Add `--cached-input` and `--cache-write` if the model has them. Include any surcharge you pay. There is one price for all prompt lengths, so if long prompts cost more, give that price. A refresh never changes it, and when it expires you have to set it again.
- **Removing.** `workq prices remove PROVIDER MODEL` forgets a price that you added or set.

Where workq cannot tell which of two prices applies, it takes the higher. A gateway might use a provider's regional endpoint, for example, so its prices include the surcharge for that, usually 10%. The ledger can therefore show a little more than you are charged.

## What workq cannot know about a gateway

workq checks every model that a reply names. If one is not in your price table, the reservation stays open. If the reply reports its own cost, the call is settled at that or at workq's own figure, whichever is higher. Bifrost is also asked not to add tools or cache markers.

All of this depends on what the gateway reports. workq cannot detect a gateway that:

- uses another model or provider than its reply names
- charges more than its catalog, or than the price you set, and does not report the cost
- tries several times and is billed for attempts that failed or timed out
- makes other paid calls for your request, such as embeddings for a cache, or guardrails
- adds text of its own, as long as the cost stays below the reservation
- reports no cache writes because the provider did not tell it about them

So set a spending limit at the gateway, and at the provider behind it. If you run the gateway, turn off its retries and fallbacks.

The limit on output covers reasoning for OpenAI's models, and for Claude and Gemini models through Bifrost. If another provider does not count reasoning towards it, the call can cost more than was reserved. workq then records the full cost and stops with an error. The same goes for a server that ignores `max_completion_tokens` because it only knows the older `max_tokens`.
