# NEXUS — Discord server management bot

NEXUS is a modular `discord.py` 2.x application for server moderation, private support tickets, self-service roles, welcome messages, configurable audit routing, and conservative message AutoMod. It uses async SQLAlchemy 2.x, SQLite by default, Alembic migrations, and pytest.

> **Honest status:** this repository contains a working implementation of the commands and features listed below, but a live Discord server/token is required to verify permissions, event delivery, OAuth scopes, and actual interactions. No live Discord integration test has been run in this environment. Review the limitations near the end before production use.

## Requirements

- Python 3.11+
- A Discord Bot Application and token
- SQLite (included) or PostgreSQL (optional)
- A test Discord server for initial command/permission checks

## Local installation

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env
```

Add the bot token to `.env`. During development, set `TEST_GUILD_IDS` to one or more test server IDs. Guild-scoped application commands sync quickly; global commands can take a while to appear in every server.

```bash
python scripts/doctor.py
python -m nexus
# or, after installation: nexus-bot
```

Database migrations run at startup. Use `ruff check .`, `ruff format --check .`, and `pytest` to run local quality checks.

## Discord Developer Portal and invite

1. Create an application and bot at [Discord Developer Portal](https://discord.com/developers/applications).
2. Reset and copy the bot token into `.env`; never commit the token.
3. Under **Bot → Privileged Gateway Intents**, enable **Server Members Intent** and **Message Content Intent** if you intend to use welcome/autoroles, message-content logs, or custom AutoMod. They must also be enabled in `.env` and may require application approval for large bots.
4. Generate an OAuth2 invite using the `bot` and `applications.commands` scopes. Grant only what the features you configure need. Common permissions include View Channels, Send Messages, Embed Links, Read Message History, Manage Channels (tickets), Manage Roles (role panels/autoroles), Manage Messages (clear/AutoMod), and the moderation permissions you plan to use (Ban Members, Kick Members, Moderate Members).
5. Place the bot's highest role above any members or roles it must moderate/manage. Discord's hierarchy is enforced by the bot and by Discord itself.
6. Invite to a test server, run `/setup`, then configure the modules described below.

Do not grant Administrator just to make setup easier. Missing permissions are reported in the command response and bot logs.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DISCORD_TOKEN` | — | Bot token; required to connect |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/nexus.db` | Async SQLAlchemy database URL |
| `TEST_GUILD_IDS` | empty | Comma-separated dev server IDs for fast command sync |
| `OWNER_IDS` | empty | Comma-separated trusted bot-owner user IDs |
| `SYNC_COMMANDS_ON_START` | `true` | Sync application commands at startup |
| `MEMBERS_INTENT` | `true` | Enables join/member events and role automation |
| `MESSAGE_CONTENT_INTENT` | `true` | Enables content-based AutoMod and optional content logs |
| `LOG_LEVEL` | `INFO` | Python log level |
| `LOG_FILE` | `logs/nexus.log` | Rotating log file; 10 MiB × 5 backups |
| `TRANSCRIPTS_DIRECTORY` | `data/transcripts` | Local ticket transcript storage |
| `TRANSCRIPT_RETENTION_DAYS` | `30` | How long local transcript files are retained |

The application does not log the token. It uses default Discord intents plus the two feature-related intents above; presence intent is not requested.

### PostgreSQL

Install the optional driver and set a PostgreSQL URL:

```bash
pip install -e ".[postgres]"
# DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@HOST:5432/nexus
```

Use a secret manager or deployment environment for database credentials. `scripts/backup.py` intentionally supports file-backed SQLite only; PostgreSQL backups must use the database provider's backup tooling.

## Feature commands

### First-run and configuration

- `/setup` — create the per-server configuration rows. It does not silently create channels or enable moderation.
- `/config tickets` — ticket category, support role, and per-user open-ticket limit.
- `/config welcome` — welcome channel/message/default role and enabled state. Supported placeholders: `{mention}`, `{user}`, `{server}`, `{member_count}`.
- `/config logs` — route one event type to a text channel; message text is excluded unless explicitly enabled.
- `/config staff` — add/remove a support or moderation staff role.
- `/config warning-ladder` — optionally timeout after a configured number of active warnings; threshold `0` disables escalation.
- `/config automod` — enable/disable custom filters and selectively set rate/mention/timeout thresholds.
- `/config automod-term` and `/config automod-domain` — manage blocked phrases and allowed domains.
- `/config automod-exclude-channel`, `/config automod-exclude-role`, `/config automod-exclude-user` — configure AutoMod exceptions.
- `/config welcome-role` — add/remove a safe role granted to new members.
- `/health` — staff-only database health probe.

For `/config tickets`, omitted channel/role options leave existing values unchanged; use `clear_category` or `clear_support_role` to remove them.

### Moderation

`/ban`, `/unban`, `/kick`, `/timeout`, `/untimeout`, `/warn`, `/warnings`, `/unwarn`, `/clear`, `/slowmode`, `/lock`, `/unlock`, `/history`, `/case`, and `/modstats`.

Moderation cases are created as `pending` before Discord actions, then marked active only after Discord confirms the action. Failed API operations are recorded as failed rather than reported as successes. Warns and their audit cases are stored transactionally. Timeouts are capped at Discord's 28-day limit; the bot periodically marks expired timeout cases. Optional warning escalation is disabled by default and can be configured with `/config warning-ladder`; it checks the bot's hierarchy and permissions before applying a timeout.

### Tickets

Run `/ticket-panel` in a text channel. Members choose a category, complete a modal, and receive a private channel. Persistent button IDs and ticket records survive a bot restart. Controls include Claim, Close, Reopen, Add member, Remove member, Transcript, and Rename. Open-ticket limits and ticket ratings are stored per server. Closed ticket channels remain available to staff for review/reopen.

`/ticket-rate` lets the ticket opener rate a closed ticket once. Ticket transcripts are HTML-escaped, generated on demand, stored under the configured local directory with restricted file permissions, and sent as an ephemeral attachment to staff. Keep this directory private and apply your organization's data-retention requirements.

### Auto roles and welcome

- `/autorole add|remove <role>` configures roles granted on join.
- `/role-panel-create`, `/role-panel-add`, `/role-panel-remove` configure persistent self-service panels.
- Public role panels reject managed, elevated, administrative, or unmanageable roles. Members can toggle one configured role at a time.
- `/config welcome` configures join messages and optional welcome roles.
- `/raid-mode enabled:true|false` manually holds new join roles for ten minutes or disables the hold. A burst of 10 joins in 30 seconds triggers a temporary role hold and staff alert; it does not mass-ban or mass-timeout members.

### AutoMod, audit events, and stats

Custom AutoMod is **disabled by default**. When enabled, it checks configured phrases, Discord invite links, optional allowed-domain rules, message rate/duplicates, mass mentions, excessive caps, and long character floods. Excluded users/roles/channels and configured staff are bypassed. It removes a violating message when possible, records a per-server event, routes an audit embed, and applies only a short configurable timeout after the configured repeat threshold when the bot can safely act. No single signal triggers a ban.

Configure audit destinations by event type: `member_join`, `member_leave`, `message_delete`, `message_edit`, `member_roles`, `member_update`, `moderation`, `ticket`, or `automod`. Message content is omitted by default. These logs are sent to the Discord channel you configure; NEXUS does not keep an additional database archive of all message contents.

- `/ping` and `/about` — lightweight status and version.
- `/stats` — server/member totals and stored ticket/case/warning counts.
- `/ticketstats` — ticket totals and average rating (staff-only).
- `/leaderboard` — recorded moderator actions for a chosen period (moderator permission required).
- `/userinfo` — public account/server details.

Statistics are computed from actual records. Missing history is shown as zero/no data, not fabricated values.

## Data and privacy

- Every operational record/config row is scoped by `guild_id`; user-facing database queries filter by the current server.
- Discord IDs are stored as integer snowflakes. SQLite and PostgreSQL are supported by the SQLAlchemy models.
- Schema changes use Alembic. Preserve applied revisions; create a new revision for every future model change.
- Message-content logging is opt-in per event type. Ticket transcripts are generated only on a staff request and may contain personal information; protect the storage directory and remove files according to your retention policy.
- Server audit settings and moderation history are retained until an administrator deletes/backs up the database. Configure access and retention in line with applicable law and server policy.

## Backups and Docker

Create an online-consistent SQLite backup using Python's SQLite backup API:

```bash
python scripts/backup.py
```

Run with Docker Compose after creating `.env`:

```bash
docker compose up -d --build
docker compose logs -f nexus
docker compose down
```

The container runs as an unprivileged user and mounts persistent `./data` and `./logs` directories.

## Tests and quality checks

```bash
pytest
ruff check .
ruff format --check .
python -m compileall -q nexus scripts
```

The automated suite covers duration parsing, AutoMod heuristics, transcript escaping, settings parsing, database isolation/schema behavior, and permission helper behavior. It uses local SQLite and does not connect to Discord. A separate test server is needed to validate OAuth permissions, gateway intents, interactions, and persistent views against Discord.

## Current scope and operational caveats

- NEXUS implements its own conservative message filters; it does not create Discord-native AutoMod rules automatically. Use Discord's built-in AutoMod as an additional platform layer if appropriate.
- The in-memory rate/duplicate window resets when the process restarts. Persisted AutoMod settings and event history remain in the database.
- Raid detection currently alerts staff and temporarily holds configured join roles; it does not automatically lock channels or punish new accounts.
- Transcript retention is local-file based. Keep `TRANSCRIPTS_DIRECTORY` on private storage and retain backups only as long as required.
- Manual Discord-side configuration is still required for privileged intents, OAuth scopes, channel/role permissions, and production command sync.
