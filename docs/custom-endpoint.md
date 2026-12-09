# Running afkLite on your own models (LiteLLM)

afkLite runs every agent through Claude Code. Claude Code speaks the Anthropic Messages API
(`POST /v1/messages`), so a server that only offers the OpenAI API (`/v1/chat/completions`:
vLLM, llama.cpp, Ollama, LM Studio, most self-hosted stacks) needs LiteLLM in front of it to
translate.

```
claude -p (agents) ──/v1/messages──▶ LiteLLM proxy ──/v1/chat/completions──▶ your server
```

Anthropic does not support non-Claude models behind Claude Code. They work when the model
handles tool calls and streaming well; check yours with **Settings → Agents & models → test
endpoint** before routing real work to it.

## 1. LiteLLM config

```yaml
# litellm.yaml
model_list:
  - model_name: local-coder                    # the name afkLite will use
    litellm_params:
      model: openai/your-model-id              # your server's model id
      api_base: http://your-server:8000/v1
      api_key: your-server-key
    model_info:                                # optional: lets afkLite fill prices/limits
      input_cost_per_token: 0
      output_cost_per_token: 0
      max_input_tokens: 131072
      max_output_tokens: 8192
  - model_name: local-small
    litellm_params: {model: openai/your-small-model, api_base: http://your-server:8000/v1, api_key: your-server-key}

litellm_settings:
  # REQUIRED for most self-hosted servers: recent LiteLLM translates /v1/messages for openai/
  # models to OpenAI's Responses API (/v1/responses), which they don't serve. This keeps it on
  # /v1/chat/completions. (Verified on LiteLLM 1.106.)
  use_chat_completions_url_for_anthropic_messages: true

general_settings:
  master_key: sk-choose-a-key                  # afkLite sends this as the gateway token
```

Run it: `pip install 'litellm[proxy]'` then `litellm --config litellm.yaml --port 4000`.

## 2. afkLite settings (Settings → Agents & models)

| field | value |
|---|---|
| Provider | `litellm` |
| Gateway base URL | `http://localhost:4000` |
| Gateway / API token | the LiteLLM `master_key` (stored only in `.agentickit/secrets.env`) |
| `sonnet` runs on | your main coding model, e.g. `local-coder` |
| `opus` runs on | your strongest model |
| `haiku` runs on | your fastest/cheapest model (researcher, summaries, digests) |
| Your models | **list models** → "add … with LiteLLM's prices and limits", then review |

Then press **test endpoint**. It sends a few tiny requests and checks: model list and auth
style, a plain message, a forced tool call, SSE streaming (and that it isn't buffered), usage
fields, prompt caching on an identical repeat, and `count_tokens`. Each failure says what to fix.

## What the kit sets for a gateway

- `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN` (inherited `CLAUDE_CODE_OAUTH_TOKEN` /
  `ANTHROPIC_API_KEY` are removed from the run so they can't win over the token)
- `ANTHROPIC_DEFAULT_{SONNET,OPUS,HAIKU,FABLE}_MODEL` from your mapping, so the routing table and
  agent files keep using aliases
- `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1` and `CLAUDE_CODE_ATTRIBUTION_HEADER=0` (both can be
  turned off under Settings)
- `CLAUDE_CODE_MAX_CONTEXT_TOKENS` = the window of the model `sonnet` maps to (Claude Code
  otherwise assumes 200k for ids it doesn't know)
- every alias you left empty goes to the `sonnet` model, and `ANTHROPIC_SMALL_FAST_MODEL` to the
  `haiku` one, so Claude Code's own background calls never ask the gateway for a Claude id
- `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `DISABLE_TELEMETRY`, `DISABLE_ERROR_REPORTING`,
  `DISABLE_AUTOUPDATER` (nothing goes to Anthropic; `models.compat.quiet: off` turns it off)
- `--permission-mode default`: the kit's permission hook decides, not Claude Code's auto-mode
  classifier (which would run on your model); `claude.permission_mode` overrides it

## Running with no Claude at all

Claude Code is only the runner here; every request goes to your gateway. Check three things:

1. **Every model call has a model.** Map all of `sonnet`, `opus`, `haiku` (empty ones fall back to
   `sonnet`). With per-role providers (`providers.json`) instead, route every role, or set
   `"main": "<provider id>"` — then unmapped roles and the kit's own side calls (summaries, skill
   audit, shift report) use it, and a provider that is down makes the stage wait; it never falls
   back to your Claude login.
2. **The Claude plan is out of the picture.** With a gateway, a main provider, or every role on
   another agent tool, the plan card, plan auto-pause and plan holds are off for the project.
3. **Limits clear themselves.** A gateway 429 holds the ticket for `models.limit_backoff_min`
   (10 min by default), then it starts again.
4. **A model the gateway turns down for a while** (`unrecognized_model` for an id its `/v1/models`
   lists) is not the ticket's failure: the stage waits the same `models.limit_backoff_min` and its
   session carries on — no handoff, finished work isn't redone — up to `models.model_retry_tries`
   (3) times, then it stops and asks. To switch model instead of waiting, set a fallback (off by
   default); runs then use it for `models.fallback_minutes` (60):

   ```yaml
   models:
     fallback:
       sonnet: qwen3-coder-30b        # by alias, or by the gateway's model id
   ```

Optional, for a corporate network: point the gateway's `/v1/models` behind the same token as the
rest (a model list that answers without a token tells anyone on the network what you run).

## Costs and limits

- Runs billed by a gateway token don't use your Claude subscription, so the plan gauges don't
  apply and the plan auto-pause is skipped (and its usage is never read).
- Claude Code prices unknown models at its own default rate; afkLite recomputes the cost of
  any model listed under **Your models** with your prices (0 for local models).
- Live per-turn token counts may read 0 through LiteLLM; the totals at the end of a run are real.
