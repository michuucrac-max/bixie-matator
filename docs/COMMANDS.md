# Matator command modules

Matator has its own command catalogue and platform adapter. Keep this implementation independent from the Discord bot.

## Structure

- `commands/core.py` contains the initial `/ping`, `/about` and `/help` commands.
- `commands/utility.py` contains lightweight runtime and utility commands, including `/status`.
- `commands/embeds.py` contains the native `/embed` form and card publisher.
- `commands/roles.py` contains native role create, rename, delete, assign and remove commands.
- `commands/registry.py` is the only place that assembles the implemented command modules.
- `app.py` calls `register_all_commands(bot)`; it must not register feature commands individually.

Each feature module exposes one function named `register_<feature>_commands(bot)`. Add that function to `_COMMAND_MODULES` only when the module has working handlers and tests.

## Embed editor

Run `/embed` to open a Matador form. The form accepts a title, description, hexadecimal colour and one optional name/value field. The result is published as a Matador card in the channel where the form was opened.

The builder uses only the documented Matador `cards` message payload: `title`, `text`, `color` and `fields`. It validates lengths, requires a title and some content, and rejects incomplete fields or invalid colours.

## Role commands

- `/role-create` creates a role with zero permissions by default. An optional permission mask is accepted only when every bit is in the documented Matador safe allow-list.
- `/role-rename` changes a selected role's name.
- `/role-delete` requires `confirm=true`.
- `/role-assign` gives a selected role to a selected member.
- `/role-remove` removes a selected role from a selected member.

All role operations require Matador Admin or Manage roles. The helper recognises the server ID and permission mask in the raw interaction context and denies the operation if either is absent or invalid. The pinned SDK's public `Interaction` interface does not define these raw context field names, so they must be verified on the test server before production use. Matador's API also validates the bot's own permissions and role hierarchy.

The permission bit positions and safe allow-list are Matador-specific. Do not import Discord permission constants or bit values. The safe allow-list deliberately excludes Admin, Manage server, Manage roles, the unmapped bit 12 and all unlisted bits.

## Implementation rules

1. Use the Matador `Bot`, `Interaction`, buttons, menus, forms and resources.
2. Do not import Discord.js, Discord.py, Discord payload builders, Discord permission constants or Discord storage.
3. Keep Matator command names and component IDs in their own namespace.
4. Validate command options and component values on the server.
5. Check Matator permissions before changing server resources. Never reuse Discord permission numbers.
6. Acknowledge interactions within the SDK's response window. Use `wait()` followed by `edit()` for work that takes longer.
7. Keep each feature's persistence scoped to its Matator server. Never rely on the Discord database.
8. Add tests for registration uniqueness, input validation, permission checks and service behaviour before enabling a feature.

## Ticket implementation note

Ticket commands will be implemented as a Matator-native feature, not by copying the Discord handlers. The old quick-report component is intentionally excluded. Before enabling private ticket creation, confirm the live interaction payload fields used for the server and the acting member; the pinned SDK exposes the raw interaction data but does not define those fields in its public interface. Do not create public channels as a fallback for a private ticket.

## Testing

Run:

```bash
python -m compileall -q src tests
python -m unittest discover -s tests -v
```

Keep command registration scoped to `MATADOR_TEST_SERVER_ID` while developing. The Matador SDK replaces the application's registered command list when the bot starts.
