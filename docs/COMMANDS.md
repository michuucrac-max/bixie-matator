# Matator command modules

Matator has its own command catalogue and platform adapter. Keep this implementation independent from the Discord bot.

## Structure

- `commands/core.py` contains the initial `/ping`, `/about` and `/help` commands.
- `commands/utility.py` contains lightweight runtime and utility commands.
- `commands/registry.py` is the only place that assembles the implemented command modules.
- `app.py` calls `register_all_commands(bot)`; it must not register feature commands individually.

Each feature module should expose one function named `register_<feature>_commands(bot)`. Add that function to `_COMMAND_MODULES` only when the module has working handlers and tests.

## Implementation rules

1. Use the Matador `Bot`, `Interaction`, buttons, menus, forms and resources.
2. Do not import Discord.js, Discord.py, Discord payload builders, Discord permission constants or Discord storage.
3. Keep Matador command names and component IDs in their own namespace.
4. Validate command options and component values on the server.
5. Check Matador permissions before changing server resources. Never reuse Discord permission numbers.
6. Acknowledge interactions within the SDK's response window. Use `wait()` followed by `edit()` for work that takes longer.
7. Keep each feature's persistence scoped to its Matador server. Never rely on the Discord database.
8. Add tests for registration uniqueness, input validation, permission checks and service behaviour before enabling a feature.

## Ticket implementation note

Ticket commands will be implemented as a Matador-native feature, not by copying the Discord handlers. The old quick-report component is intentionally excluded. Before enabling private ticket creation, confirm the live interaction payload fields used for the server and the acting member; the pinned SDK exposes the raw interaction data but does not define those fields in its public interface. Do not create public channels as a fallback for a private ticket.

## Testing

Run:

```bash
python -m compileall -q src tests
python -m unittest discover -s tests -v
```

Keep command registration scoped to `MATADOR_TEST_SERVER_ID` while developing. The Matador SDK replaces the application's registered command list when the bot starts.
