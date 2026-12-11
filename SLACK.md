# Slack bot setup

`slack_bot.py` answers Guardicore docs questions in Slack using Claude and the
local index (`data/docs.db`). It uses Socket Mode, so it needs no public URL.
It runs wherever you run it (your Mac, a VM) and must be running to answer.

## 1. Create the Slack app

1. https://api.slack.com/apps -> **Create New App** -> **From a manifest** -> pick your workspace.
2. Paste `slack-app-manifest.yaml` -> Create. (A workspace admin may need to approve the app.)
3. **Basic Information -> App-Level Tokens -> Generate Token**, scope `connections:write`. This is `SLACK_APP_TOKEN` (`xapp-...`).
4. **Install App -> Install to Workspace**. The **Bot User OAuth Token** is `SLACK_BOT_TOKEN` (`xoxb-...`).
5. Invite the bot to your private channel: `/invite @Guardicore Docs`.
6. Get the channel ID: channel name -> **About** -> bottom of the panel (`C...`/`G...`).

## 2. Configure (secrets stay out of git)

```
cp .env.example .env      # .env is git-ignored
# fill in SLACK_BOT_TOKEN, SLACK_APP_TOKEN, ALLOWED_CHANNEL_IDS
# Anthropic credentials: set ANTHROPIC_API_KEY in .env, or run `ant auth login`
```

`ALLOWED_CHANNEL_IDS` is required: the docs are gated, so the bot answers only in
channels you list. DMs are ignored unless the sender is in `ALLOWED_USER_IDS`.
Never paste tokens into chat, tickets or the repo.

## 3. Run

```
set -a; source .env; set +a
uv run python slack_bot.py
```

Ask in the channel: `@Guardicore Docs how do I install the agent on Linux?`
Replies go in a thread, and follow-up messages in that thread keep context.

## Behavior

- Searches the latest version first; falls back to older versions only when nothing matches.
- Every answer starts with the version banner, and older-version answers carry a warning.
- Read-only: the model can only call `search_docs`, `get_page`, `index_status`. No web or file access.
- Doc text is treated as untrusted data (prompt-injection guard in the system prompt).
- Model: `claude-opus-5-5` (override with `CLAUDE_MODEL`); effort `medium` (`CLAUDE_EFFORT`).
  Refusals fall back server-side. Billing is per token on your Anthropic API account.

## Operating notes

- The bot reads whatever is in `data/docs.db`. Refresh the index on the machine
  running the bot: `uv run python login.py` (MFA) then `./run_all.sh`. Sync needs
  your interactive login, so it cannot run unattended.
- Anyone in an allowed channel sees the answers. Use a private channel limited to
  people who already have Akamai access, and confirm Akamai's terms permit this.
- If the machine sleeps or the process stops, the bot goes offline.
- Logs print to the terminal; questions are not stored by the bot.
