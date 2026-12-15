# Cost model

## Principles

1. **No cost without approval.** Paid model calls are blocked until the
   owner sets a global monthly limit in Finance. The default is 0, which
   means blocked.
2. **No unknown prices.** A paid model call is refused unless the owner has
   entered that model's price, in USD per million input and output tokens.
   Vendor price lists change, so the lab does not ship prices.
3. **Check before the call, record after it.**

## Budget checks

Before every call the worker estimates the cost:

```
estimate = (prompt_chars / 3 + 1) × input_price / 1e6 + max_output_tokens × output_price / 1e6
```

Three characters per token over-estimates the input on purpose. The output
is costed at the role's full `max_output_tokens`. The estimate is checked
against these limits, in order:

| Limit | Set in | Default |
| --- | --- | --- |
| Job budget | Directive form (default 2.00 USD), or the job view during a run | 2.00 USD |
| Provider monthly limit | Finance → provider limits | none |
| Global monthly limit | Finance | **0 = paid calls blocked** |

If any check fails, the job pauses with a budget approval. The owner can
raise the job budget and resume, or cancel. Free providers (Ollama, ComfyUI)
skip the global check.

## Recording

Every call creates a `provider_calls` row with the provider, model, role,
job, task, input and output tokens as reported by the vendor, the cost
computed from the stored price, latency and status. Finance shows spending
this month by model, by job and by day.

## Spending limits

- The number of attempts is capped by `max_task_attempts` (default 3) and
  `max_fix_cycles` (default 2) per job.
- A typical software job makes 6 language-model calls (requirements, market,
  creative, architecture, implementation, review), plus 2 per fix cycle.
- Set a spending limit in each vendor console too. This is the second,
  independent safeguard.

## Proposed budget (not approved)

The Notion plan proposes 500 PLN per month. Until the owner confirms an
amount, the lab stays at 0 (blocked) for paid providers. Local Ollama models
cost nothing per call.
