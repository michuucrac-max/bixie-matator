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
| Python library source | [Bjarnos/matador-chat](https://github.com/Bjarnos/matador-chat/) |
| REST API documentation | [API reference](https://matador.bjarnos.dev/api/) |
| REST API specification | [OpenAPI JSON](https://matador.bjarnos.dev/api/openapi.json) |
| Matador-hosted Python integration page | [matador.chat/i/python](http://matador.chat/i/python) |
| Expanded Bixie reference | [SDK, API and compatibility guide](https://github.com/michuucrac-max/bixie-web/blob/main/docs/MATADOR_EXTERNAL_REFERENCE.md) |

These are external references, not Bixie-owned services. They may change independently. A platform-hosted integration page does not prove that Bixie or the SDK is officially endorsed.

## Bixie Bridge integration

Bixie Bridge is installed as a Python dependency and imported directly by the existing Matator process. The matching JavaScript package is installed in the Bixie Discord repository. Both applications call the same versioned translation rules in their own runtimes; Bixie Bridge does not run as a central translator server, separate bot, daemon or public API.

The Bridge package is responsible for deterministic payload conversion. Discord and Matator clients, credentials, command registries and primary storage remain inside their respective repositories.

The authenticated localhost endpoint mentioned in the `/import` section below is a separate, narrow handoff used only so the Node.js process can verify a Discord invite and provide a filtered structure snapshot to this Python process. It is not the Bixie Bridge runtime and does not relay ordinary messages or live events.

## Documentation

- [Command reference](docs/COMMANDS.md) — the live command catalogue, permissions and safeguards.
- [Command examples and Spanish meanings](docs/EXAMPLES.md) — practical slash-command examples, form walkthroughs, import checklist, troubleshooting and a small Spanish glossary. Command identifiers remain in English.

## Current status

The project registers a modular, test-server-only command catalogue:

- `/ping` — checks whether Bixie is responding.
- `/about` — shows information about this Matator instance.
- `/help` — lists the available commands.
- `/status` — shows whether the Matator process is online and its uptime.
- `/embed` — opens a form to create and publish a Matator embed card.
- `/role-create` — creates a role with no permissions by default; optional permissions are restricted to the checked Matator safe allow-list.
- `/role-rename` — renames a selected role.
- `/role-delete` — deletes a selected role only after explicit confirmation.
- `/role-assign` — assigns a selected role to a selected member.
- `/role-remove` — removes a selected role from a selected member.
- `/import` — imports channels, categories, roles, supported permissions and role colours from a verified Discord server.

The catalogue is assembled centrally through `commands/registry.py`. Embed cards use Matator's documented `cards` message payload and its native form interactions. Role operations use Matator's own role/member resources and permission bitfield. They do not reuse Discord command definitions, payload builders, permission values or storage.

### Discord server import

Run `/import` inside the destination Matator server. The caller must have Matator Admin. The form asks for a Discord invite link and the matching Discord server ID. Before showing a confirmation preview, Bixie's Discord process verifies that the invite belongs to that ID, that Bixie is already a member of the source server, and that Bixie has Discord Administrator permission there.

The Discord bot token stays inside the Node.js Discord process. Matator receives a filtered source snapshot over a short-lived, authenticated localhost-only bridge; the token is not passed to the Python process. Import stores source-to-destination role and channel IDs in a local state file under `.state/discord-imports.json` inside `MATATOR_HOME`. Re-running the same import updates the linked resources and reapplies their order instead of creating duplicates. If a previous release created roles before this mapping existed, the importer can adopt a majority of uniquely matching existing roles by name and translated permissions; unmatched roles are reported and are not recreated during reconciliation. Existing unrelated Matator resources are retained. The first import creates missing roles and channels; later imports update saved IDs and create only channels missing from a partially completed first run. It does not import members, role assignments, messages or threads.

Discord permission bits are mapped by permission name to the documented Matator permission bit positions. Unsupported permissions are omitted and counted. Discord's decimal RGB role colours are converted to Matator-style hexadecimal strings. Existing roles are edited in place, then Matator's role-order endpoint receives the matched role IDs in source hierarchy order (highest Discord role first). Matator's channel-order endpoint receives the channel IDs and translated parent IDs, which restores both channel order and category nesting instead of relying on channel creation order.

Channel visibility receives extra care: each imported category and channel gets an explicit Matator default-role View channel allow/deny derived from the source server's `@everyone` baseline and channel/category overwrites. Voice and stage channels also receive an explicit Connect allow/deny. Member-specific overwrites cannot be recreated without importing members, so those entries are skipped. For the affected View channel or Connect bits, the importer denies the default role and neutralises matching role-level channel allows on that channel. This deliberately makes some channels more restrictive than their Discord source; review channels with skipped member-specific entries and adjust access manually after import. If Matator rejects the default-role access overwrite, the channel is deleted rather than retained with unknown visibility; if deletion also fails, its ID is returned for manual review. The importer uses the destination server ID as Matator's default-role reference for channel overwrites. Other server-wide `@everyone` base permissions are not directly rewritten; only the per-channel visibility/connectivity baseline and supported channel overwrites are translated.

Role commands require the Matator Admin or Manage roles permission in the interaction context. The permission check fails closed when Matator does not provide a recognised permission mask or server ID. The pinned community SDK exposes raw interaction data but does not formally specify those context fields; verify them with the configured test server before relying on role management. Matador's API remains the final authority and may reject changes when the bot lacks permission or role hierarchy.

The obsolete quick-report component is not included. The visible command and response language is British English.

The detailed command catalogue, form limits, role permission rules and test instructions are documented in [docs/COMMANDS.md](docs/COMMANDS.md). Practical examples and Spanish command meanings are in [docs/EXAMPLES.md](docs/EXAMPLES.md). The external SDK/API overview and compatibility warning are available in the [Bixie Matator external reference](https://github.com/michuucrac-max/bixie-web/blob/main/docs/MATADOR_EXTERNAL_REFERENCE.md).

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
- Do not copy Discord permission constants or numbers directly; use the explicit permission translation table.
- Do not log tokens, authorisation headers or private interaction content.
- Use a test server until the full command catalogue is ready.

## Language

User-facing Bixie Matator text is written in British English (en-GB).
