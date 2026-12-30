# Bixie Matator

The independent Matator implementation of Bixie.

This repository is deliberately separate from the Discord bot repository. It owns its own runtime, commands, dependencies, configuration and future storage. It must never import Discord modules or write to Discord storage.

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

The catalogue is assembled centrally through `commands/registry.py`. Embed cards use Matator's documented `cards` message payload and its native form interactions. Role operations use Matator's own role/member resources and permission bitfield. They do not reuse Discord command definitions, payload builders, permission values or storage.

Role commands require the Matator Admin or Manage roles permission in the interaction context. The permission check fails closed when Matator does not provide a recognised permission mask or server ID. The pinned community SDK exposes raw interaction data but does not formally specify those context fields; verify them with the configured test server before relying on role management. Matador's API remains the final authority and may reject changes when the bot lacks permission or role hierarchy.

The obsolete quick-report component is not included. The visible command and response language is British English.

The detailed command catalogue, form limits, role permission rules and test instructions are documented in [docs/COMMANDS.md](docs/COMMANDS.md).

## Requirements

- Python 3.11 or newer.
- A bot application and bot token created in the Matador developer portal.
- A Matador test server ID for the first run.

The project uses the community-maintained `matador-chat` Python SDK. It is not an official Matador package.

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

Use the bot token and application ID from the Matador developer portal. Keep `MATADOR_TEST_SERVER_ID` set while developing. Do not enable global command registration until the complete production command catalogue is ready: Matador's SDK replaces the application's whole command list when the bot starts.

The Pelican Node.js 22 image used by this style of Altare server includes Python 3, Git and curl. The bridge downloads the pip zip application and installs dependencies under the Matator checkout, rather than modifying the container's system Python packages. Python 3.11 or newer is required.

Both processes share the Altare container's CPU, memory and filesystem limits.

## Project structure

```text
src/bixie_matator/
  config.py
  app.py
  main.py
  commands/
    __init__.py
    core.py
    utility.py
    embeds.py
    roles.py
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
- Keep Matator server IDs, roles, permissions and storage scoped to Matator.
- Do not copy Discord permission values into Matator.
- Do not log tokens, authorisation headers or private interaction content.
- Use a test server until the full command catalogue is ready.

## Language

User-facing Bixie Matator text is written in British English (en-GB).
