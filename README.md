# Bixie Matator

The independent Matator implementation of Bixie.

This repository is deliberately separate from the Discord bot repository. It owns its own runtime, commands, dependencies, configuration and future storage. It must never import Discord modules or write to Discord storage.

## Current status

This is the initial runtime foundation. It currently registers a small, test-server-only command set:

- `ping` — confirms that the Matator bot is responding.
- `about` — identifies this as Bixie's independent Matator instance.
- `help` — lists the starter commands.

Features from the Discord bot will be rebuilt against Matator's native API and permission model. Discord command definitions, event payloads, permission bitfields and storage are not reused as platform implementations.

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

Bixie Matator is intended to run as a child process inside the existing Altare application, alongside the Node.js Discord bot. It does not require a second Altare application.

The Node.js process manager and the Discord command that starts Matator are a separate integration task in the Discord repository. This repository will not contain Discord.js code or modify the Discord runtime.

The Matator process must be started on demand, not automatically at every Bixie startup. The future Bixie control command must:

1. Check the developer allow-list.
2. Detect whether the Matator process is already running.
3. Start only this project in its own working directory.
4. Report startup failures without terminating the Discord bot.
5. Prevent duplicate Matator instances.

Both processes will share the Altare container's CPU, memory and filesystem limits.

## Project structure

```text
src/bixie_matator/
  config.py
  app.py
  main.py
  commands/
    core.py
tests/
.env.example
pyproject.toml
requirements.txt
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
