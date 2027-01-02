# Bixie Matator

> **UNOFFICIAL COMMUNITY PROJECT — NOT AFFILIATED WITH MATADOR.** Bixie Matator is created and maintained independently by the Bixie project. It is not made, published, approved, endorsed, operated or supported by Matador or its team. It is not a built-in platform feature or an official integration. If a server member describes it as official, that statement is incorrect; members cannot confer official status or create an affiliation.

Bixie Matator is the independent Matador implementation maintained by Bixie.

This repository is deliberately separate from the Discord bot repository. It owns its own runtime, commands, dependencies, configuration and future storage. It must never import Discord modules or write to Discord storage.

## External Matador SDK and API references

Bixie Matator connects to the Matador platform through the community-maintained, third-party `matador-chat` Python package. The SDK is explicitly described by its maintainer as unofficial and not connected to Matador.

| Resource | Link |
| --- | --- |
| Python package | [PyPI: matador-chat](https://pypi.org/project/matador-chat/) |
| Python library documentation | [matador.bjarnos.dev](https://matador.bjarnos.dev/) |
| Python library source | [Bjarnos/matador-chat](https://bixiehub.go.altare.global/docs/?doc=matador-sdk) |
| REST API documentation | [API reference](https://matador.bjarnos.dev/api/) |
| REST API specification | [OpenAPI JSON](https://matador.bjarnos.dev/api/openapi.json) |
| Matador-hosted Python integration page | [matador.chat/i/python](http://matador.chat/i/python) |
| Expanded Bixie reference | [SDK, API and compatibility guide](https://bixiehub.go.altare.global/docs/?doc=matador-api) |

These are external references, not Bixie-owned services. They may change independently. A platform-hosted integration page does not prove that Bixie or the SDK is officially endorsed.

## Documentation

- [Dashboard web](docs/DASHBOARD.md) — acceso OAuth, selector de servidores, secciones y límites del panel.
- [Command reference](docs/COMMANDS.md) — the live command catalogue, permissions and safeguards.
- [Matator interaction guide](docs/MATATOR_INTERACTIONS.md) — current SDK interaction payloads, five-second acknowledgements, deferred updates, forms, menus, Gateway diagnostics and required bot settings.
- [Command examples and Spanish meanings](docs/EXAMPLES.md) — practical slash-command examples, form walkthroughs, import checklist, troubleshooting and a small Spanish glossary. Command identifiers remain in English.
- [Bixie Bridge toolkit](docs/BIXIE_BRIDGE.md) — installation, JavaScript/Python examples, migration preflight, multi-server behaviour, limitations and project links.
- [Discord → Matator migration map](docs/DISCORD_MATATOR_MIGRATION.md) — complete source catalog, current Matator coverage, native migration rules and pending modules.

## Interaction reliability

Bixie defers slow commands and component callbacks before calling remote Matator APIs. Component updates use `wait(update=True)` followed by `edit`; ordinary command responses use a private deferred reply when needed. The `INTERACTION` Gateway diagnostic logs the component/command route and whether a handler is registered, without logging submitted values or interaction tokens. See [MATATOR_INTERACTIONS.md](docs/MATATOR_INTERACTIONS.md) for the current SDK contract and live troubleshooting.

## Current status

Security settings, reports and moderation cases are stored separately per Matator server in `$MATATOR_HOME/.state/security.json`. Automatic reaction rules use `$MATATOR_HOME/.state/auto-reactions.json`. Automatic filters only remove the flagged message and write an optional moderation log; they never issue automatic kicks or bans. Manual moderation actions use Matator's native member and message APIs and enforce Matator permission bits. Successful actions are recorded as numbered server-scoped cases and can be reviewed with `/mod action:cases` and `/mod action:case value:1`, or from text with `b;mod cases` and `b;mod case 1`.

Matator also accepts text commands independently of Discord. Use `b;` or `b!` before any registered command; the text router calls Matator's own registered command handler and uses Matator permissions and storage. Message Content must be enabled for the bot in the Matator developer settings.

- `b;help` — lists the Matator command catalogue.
- `b;purge 25` — deletes up to 25 recent messages in the current text channel; optional member filtering is supported with `b;purge 25 @member`.
- `b;purgeall 250 confirmar` — deletes up to 250 accessible messages after explicit confirmation.
- `b;mod cases` and `b;mod case 1` — review the saved moderation history.

The project registers a modular, test-server-only command catalogue:

- `/dashboard` — opens the private native Matator control panel.
- `/tools` and `/social` — open the corresponding native panels directly.
- `/voice` — connect Bixie to a selected Matator voice channel, check the connection or leave it.
- `/security`, `/security-config`, `/mod` and `/report` — native security, filters, moderation and private member reports.
- `/autoreact` — server-scoped automatic reactions by channel and optional keyword.
- `/ping` — checks whether Bixie is responding.
- `/about` — shows information about this Matator instance.
- `/help` — lists the available commands.
- `/status` — shows whether the Matator process is online and its uptime.
- `/diagnostics` — creates a private, read-only support report without exposing tokens, IDs or message content; the text alias is `b;diagnostico`.
- Rotating Matator profile status — cycles 11 Bixie messages every 30 seconds using the native account API, with cached server/member/uptime placeholders; the online presence setting is left untouched.
- Global Bixie profile banner — reuses the existing animated `profileBanner` attachment from Discord, refreshes its signed CDN URL, checks its real dimensions, and proportionally upscales undersized files to a 680 px width / 240 px height compatibility floor without cropping or dropping GIF frames. It uploads the prepared image to Matator media, applies it through `PATCH /me`, then confirms that `GET /me` returns a banner. Those dimensions are a compatibility target for the shared Bixie asset, not a Matator-published minimum. No new command or duplicate image is created.
- `/embed` — opens a compact, step-by-step card builder with a private preview and publish controls.
- `/role-create` — creates a role with no permissions by default; optional permissions are restricted to the checked Matator safe allow-list.
- `/role-rename` — renames a selected role.
- `/role-delete` — deletes a selected role only after explicit confirmation.
- `/role-assign` — assigns a selected role to a selected member.
- `/community-setup` — opens one private, section-based setup panel for welcome, farewell, CAPTCHA verification, suggestions, introductions, polls, events and announcements.
- `/community-test feature:welcome` (or another feature) — runs a real feature test; without a feature, it runs the full read-only diagnostics.
- `/suggest` and `/introduce` — member-facing private forms for community suggestions and introductions.
- `/role-remove` — removes a selected role from a selected member.
- `/role-setup` — builds a Unicode emoji reaction-role panel; adding/removing a reaction grants/removes its mapped role.
- `/autorole-add`, `/autorole-remove` and `/autorole-list` — manage automatic roles for members who join in future.
- `/counter-setup` and `/counter-remove` — create a live member, channel or role counter in a new or existing text channel, then restore its previous name.
- `/import` — imports channels, categories, roles, translated role permissions and role colours from a verified Discord server. Channel permission overwrites are not copied.
- `/bridge` — connects an explicitly selected Matator text channel with an explicitly selected Discord text channel using Bixie Relay. Setup is mutual, text-only and applies a five-second per-user cooldown.

The `/voice` command is optional and requires Matator's WebRTC extra (`pip install -e ".[voice]"`) to be installed manually in a separate maintenance step. Bixie does not install the large WebRTC/FFmpeg dependencies during normal startup, so a missing extra cannot prevent Matator from launching. Without it, the command reports that voice is unavailable. When installed, Bixie can join one Matator voice call at a time and leave it; the SDK does not let bots hear other call participants, so this is not listening, transcription or TTS. `/voice-rooms` remains the separate temporary-room creator.

The bot also rotates 11 Matator custom profile status messages by default every 30 seconds, mirroring Bixie's expanded Discord copy. It resolves `{servers}`, `{members}` and `{uptime}` from Matator's own cache and uptime; incomplete member caches are shown as unavailable rather than as a partial count. Set `MATATOR_ROTATING_STATUSES` to a pipe-separated list of messages and `MATATOR_STATUS_INTERVAL` to change the rotation interval; set the list to `off` to disable it. Matator exposes one custom status string, so Discord activity types such as Playing or Streaming are not reproduced. This changes the custom status text, not the online/idle presence. BixiePL plugins are managed by the separate [BixiePL project](https://github.com/michuucrac-max/bixiepl). Approved local plugins can register Matator slash and prefix commands, buttons, menus, forms, suggestions, Gateway events and scheduled tasks without editing the Matator core. Plugin folders live in `$MATATOR_HOME/plugins/<plugin_id>`; state and plugin-owned data live under `$MATATOR_HOME/.state/`. Use `/plugins` or `b;plugins` to list, inspect, approve, enable, disable, reload or revoke a plugin. Management actions are restricted to the verified Bixie developer IDs supplied by the Discord process through `MATATOR_PLUGIN_ADMIN_IDS`. See [docs/PLUGINS.md](docs/PLUGINS.md) before installing an extension. Approval is a trust check, not a Python sandbox; only run reviewed plugin code.

The catalogue is assembled centrally through `commands/registry.py`. The community suite is registered in `commands/community.py` and stores per-server configuration in `$MATATOR_HOME/.state/community.json`. Administrators use one `/community-setup` panel instead of a separate setup command for each feature. It configures join/leave messages, up to 20 independent CAPTCHA panels, suggestions, introductions, native polls, planned events and announcements. CAPTCHA methods mirror the supported parts of Bixie's Discord flow: private one-use codes, maths challenges and word-sequence buttons, each with expiry and attempt limits. `/community-test feature:welcome` sends the configured welcome template to the administrator's direct messages, using their actual user and server placeholders. Other feature choices exercise the configured CAPTCHA, suggestion, introduction, reaction-role, counter and embed paths; the command without a feature remains a read-only diagnostic. CAPTCHA tests never grant a role, temporary suggestion/introduction test cards are deleted after sending, reaction tests use Bixie's own reaction, and counter tests restore the original channel names. Member submission commands `/suggest` and `/introduce` remain separate. The role setup module stores reaction panels, autoroles and counters under `$MATATOR_HOME/.state/role-setup.json`. Reaction roles listen for `REACTION_ADD` and `REACTION_REMOVE`; autoroles listen for `MEMBER_JOIN`. Counters can use existing or newly created text channels; removing a counter restores its previous name without deleting the channel. The systems do not reuse Discord command definitions, payload builders, permission values or storage.

### Bixie Bridge toolkit

The standalone [Bixie Bridge project](/matador?doc=bridge) is a bot-portability and API-compatibility toolkit. It is separate from the `/bridge` message-relay command described below. Use [docs/BIXIE_BRIDGE.md](docs/BIXIE_BRIDGE.md) for installation and migration examples, or open the toolkit's [integration guide](/matador?doc=bridge#requirements-and-installation) and [compatibility matrix](/matador?doc=bridge#current-capabilities-and-limits).

### Bixie Relay

Run `/bridge` in the Matator server and choose **Setup**. Select the Matator text channel that should receive messages from Discord, then enter the Discord invite link and its server ID. Bixie verifies that the invite belongs to that ID and that the Discord bot is already a member. Then run `/bridge setup` in Discord, select the Discord text channel that should receive Matator messages, and enter the Matator invite and server ID. The connection becomes active only when both selected channels and both server IDs match. The command's current invocation channel is not used as an implicit destination.

Use `/bridge status` to check the connection and `/bridge disconnect` to remove the Matator side. Discord has matching `/bridge status` and `/bridge disconnect` subcommands. Messages are relayed as text with the source platform and username. Each user has a five-second cooldown; bot messages, webhooks, mentions and attachment-only messages are not relayed. The initial version does not copy attachments, embeds, reactions or edits.

The Matator configuration is stored independently at `$MATATOR_HOME/.state/bridge.json`. The local transport is authenticated and bound to localhost; the Discord token is never passed to Matator.

### Discord server import

Run `/import` inside the destination Matator server. The caller must have Matator Admin. The form asks for a Discord invite link and the matching Discord server ID. Before showing a confirmation preview, Bixie's Discord process verifies that the invite belongs to that ID, that Bixie is already a member of the source server, and that Bixie has Discord Administrator permission there.

The Discord bot token stays inside the Node.js Discord process. Matator receives a filtered source snapshot over a short-lived, authenticated localhost-only bridge; the token is not passed to the Python process. Import stores source-to-destination role and channel IDs in a local state file under `.state/discord-imports.json` inside `MATATOR_HOME`. Re-running the same import updates the linked resources and reapplies their order instead of creating duplicates. If a previous release created roles before this mapping existed, the importer can adopt a majority of uniquely matching existing roles by name and translated permissions; unmatched roles are reported and are not recreated during reconciliation. Existing unrelated Matator resources are retained. The first import creates missing roles and channels; later imports update saved IDs and create only channels missing from a partially completed first run. It does not import members, role assignments, messages or threads.

Discord permission bits are mapped by permission name to the documented Matator permission bit positions. Unsupported permissions are omitted and counted. Discord's decimal RGB role colours are converted to Matator-style hexadecimal strings. Existing roles are edited in place, then Matator's role-order endpoint receives the matched role IDs in source hierarchy order (highest Discord role first). Matator's channel-order endpoint receives the channel IDs and translated parent IDs, which restores both channel order and category nesting instead of relying on channel creation order.

Channel categories, channels, hierarchy and order are imported without copying channel-specific permission overwrites. This includes category rules, channel rules, `@everyone` overrides, role-specific channel rules and member-specific exceptions. The importer does not call Matador's channel-overwrite API, and a permission error can no longer cause an otherwise valid channel or category to be deleted. Newly created channels and categories use Matador's default access settings; existing destination channel permissions are left untouched. Role-level permissions are still translated and imported with their roles. Review destination access settings before opening the server, especially for channels that were private in Discord.

Role commands require the Matator Admin or Manage roles permission in the interaction context. The permission check fails closed when Matator does not provide a recognised permission mask or server ID. The pinned community SDK exposes raw interaction data but does not formally specify those context fields; verify them with the configured test server before relying on role management. Matador's API remains the final authority and may reject changes when the bot lacks permission or role hierarchy.

The obsolete quick-report component is not included. The visible command and response language is British English.

The detailed command catalogue, form limits, role permission rules and test instructions are documented in [docs/COMMANDS.md](docs/COMMANDS.md). Practical examples and Spanish command meanings are in [docs/EXAMPLES.md](docs/EXAMPLES.md). The external SDK/API overview and compatibility warning are available in the [Bixie Matator external reference](/matador?doc=reference).

## Requirements

- Python 3.11 or newer.
- A bot application and bot token created in the Matador developer portal.
- A Matador test server ID for the first run.

The project uses the community-maintained `matador-chat` Python SDK. It is not an official Matador package. The required dependency constraint is `matador-chat>=0.5.0,<0.6.0` in both `pyproject.toml` and `requirements.txt`. The importer relies on the SDK Gateway cache, which was introduced in version `0.2.0`; the older `0.1.x` release does not initialise or update `bot.cache`. The application logs the installed SDK version and refuses to start an import without cache support.

## Local setup

```bash
python -m venv .venv
```

Activate the virtual environment, then install:

```bash
python -m pip install -e .
```

Copy `.env.example` to `.env` and fill in the credentials:

```env
MATADOR_TOKEN=your_bot_token
MATADOR_APP_ID=your_application_id
MATADOR_TEST_SERVER_ID=your_test_server_id
MATADOR_ALLOW_GLOBAL_COMMANDS=false
MATATOR_ROTATING_STATUSES=
MATATOR_STATUS_INTERVAL=60
MATADOR_LOG_LEVEL=INFO
```

Start the bot:

```bash
python -m bixie_matator
```

Or run the installed entry point:

```bash
bixie-matator
```

## Command-registration safety

The Matador SDK replaces the application's command list when a bot starts.

For that reason, this project refuses to start command registration globally unless `MATADOR_ALLOW_GLOBAL_COMMANDS=true` is explicitly set. During development, set `MATADOR_TEST_SERVER_ID` so commands are registered only in the test server. Do not use a production application for partial feature tests.

Before enabling global registration, review the complete command catalogue and confirm that it is ready to replace the live list.

## Altare deployment notes

Bixie Matator runs as a child process inside the existing Altare application, alongside the Node.js Discord bot. It does not require a second Altare application.

The small control-plane bridge lives in the separate Bixie Discord repository. It clones or fast-forward updates this repository in its own working directory, installs Python packages into a Matator-local dependency folder, then starts `python -m bixie_matator` as a separate process. This repository contains no Discord.js code and does not modify the Discord runtime.

For `/import`, the Discord repository also starts a separate localhost-only HTTP bridge. It uses the already-authenticated Discord.js client to verify the invite, source server and bot Administrator permission, then returns only a bounded snapshot of roles and channels. A random bearer token is generated for each Bixie process lifetime and passed only to the Matator child process. The route is bound to `127.0.0.1`; it is not part of the public website API.

Matator is controlled by verified Bixie developers through Discord:

- `b;ejecutar matator` starts the separate process.
- `b;reload matator` stops it, updates this repository from `main`, refreshes its isolated Python dependencies, and starts it again.
- `b;apagar matator` stops only Matator; the Discord bot stays online and Matator can be started again.

The bridge checks the developer allow-list, detects duplicate operations, reports setup failures to the console, and stops the child process during Bixie's graceful shutdown.

Add these protected environment variables to the existing Altare application:

```env
MATADOR_TOKEN=
MATADOR_APP_ID=
MATADOR_TEST_SERVER_ID=
MATADOR_ALLOW_GLOBAL_COMMANDS=false
MATATOR_HOME=/tmp/bixie-matator
MATATOR_PYTHON=python3
```

`MATATOR_HOME` selects the isolated source checkout used by Bixie's launcher. The Python child process receives a separate data home at `.matator-data/.state` inside the Bixie application storage, which is excluded from Git and persists independently of the temporary `/tmp` checkout. On the first launch after this change, Bixie copies any existing `.state` files from the old checkout when the persistent copy does not already exist; it never overwrites newer persistent files or deletes the old copy. Set `BIXIE_MATATOR_STATE_HOME` in Bixie's protected environment to use a different persistent Altare disk path.

### Optional OAuth web dashboard

Bixie Matator also includes an optional authenticated web dashboard. It is enabled only when `MATATOR_DASHBOARD_URL` and an OAuth client ID are configured. The client ID defaults to `MATADOR_APP_ID`; an explicit client ID and client secret can be supplied with `MATATOR_DASHBOARD_OAUTH_CLIENT_ID` and `MATATOR_DASHBOARD_OAUTH_CLIENT_SECRET`.

For the Bixie-managed Altare deployment, the public dashboard and OAuth callback are:

- Dashboard: `https://bixiematator.go.altare.global/`
- OAuth2 redirect URI: `https://bixiematator.go.altare.global/auth/callback`

Use these protected variables:

```env
MATATOR_DASHBOARD_URL=https://bixiematator.go.altare.global
MATATOR_DASHBOARD_OAUTH_CLIENT_ID=
MATATOR_DASHBOARD_OAUTH_CLIENT_SECRET=
```

When started by Bixie, the dashboard binds privately to `127.0.0.1:10001` and Bixie's Express application proxies the dedicated `bixiematator.go.altare.global` hostname to it. Do not expose port 10001 as a separate public Altare port. Register the exact callback URL above in the Matador developer portal. Dashboard sessions are held in process memory, so restarting Matator can require users to sign in again. This web dashboard is a Bixie feature, not an official Matador panel.

No Discord token needs to be added to Matator's environment manually. The Discord import bridge obtains access through the existing Node.js Discord client. Keep the Discord bot token in the existing protected `TOKEN` variable and never paste it into Matator.

Use the bot token and application ID from the Matador developer portal. Keep `MATADOR_TEST_SERVER_ID` set while developing. Do not enable global command registration until the complete production command catalogue is ready: Matador's SDK replaces the application's whole command list when the bot starts.

The Pelican Node.js 22 image used by this style of Altare server includes Python 3, Git and curl. The bridge downloads the pip zip application and installs dependencies under the Matator checkout, rather than modifying the container's system Python packages. Python 3.11 or newer is required.

Both processes share the Altare container's CPU, memory and filesystem limits.

## Project structure

```text
src/bixie_matator/
  config.py
  app.py
  main.py
  discord_import.py
  commands/
    __init__.py
    core.py
    utility.py
    embeds.py
    roles.py
    role_setup.py
    community.py
    imports.py
    registry.py
tests/
docs/
  COMMANDS.md
.env.example
pyproject.toml
requirements.txt
```

## Tests

Run the syntax compilation and unit test suite before updating the production command catalogue:

```bash
python -m compileall -q src tests
python -m unittest discover -s tests -v
```

## Security

- Never commit `.env`, bot tokens or session files.
- Store production credentials in Altare's protected environment variables.
- Keep Matator server IDs, roles, permissions and storage scoped to the Matator server.
- Community settings and suggestion records are stored separately under `$MATATOR_HOME/.state/community.json`.
- CAPTCHA verification assigns the configured safe role only after a challenge succeeds; it does not configure channel access. Review Matador channel permissions manually. Code and maths challenges also require direct messages to work and Matator to deliver private-message `MESSAGE_CREATE` events.
- Never expose administrator-level roles through reaction-role panels or autoroles; roles are filtered both when a panel is built and again when a reaction is processed.
- Enable Matador's **Server members** bot setting before creating a member counter.
- Do not copy Discord permission constants or numbers directly; use the explicit permission translation table.
- Do not log tokens, authorisation headers or private interaction content.
- Use a test server until the full command catalogue is ready.

## Language

User-facing Bixie Matator text is written in British English (en-GB).


## Licence

This repository is marked **All Rights Reserved**. See [LICENSE](LICENSE). Third-party dependencies and separately credited materials retain their own licences and rights. Do not assume that public repository visibility grants permission to redistribute or reuse this source.
