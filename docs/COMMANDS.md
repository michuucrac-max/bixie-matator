# Matator command reference

Bixie Matator is an independent bot implementation. This document describes commands that are currently registered in this repository; it is not a catalogue of every feature available on the Matador platform.

## Command catalogue

| Command | Purpose | Access and safeguards |
| --- | --- | --- |
| `/ping` | Check whether the bot responds. | Private reply. |
| `/about` | Describe this Matator instance. | Confirms that its runtime, commands and data are separate from the Discord bot. |
| `/help` | List the registered commands. | Updated with the central command registry. |
| `/status` | Show whether the process is online and its uptime. | Does not expose host details or internal process information. |
| `/embed` | Open the native embed-card form. | Validates every field before publishing a Matador card in the original channel. |
| `/role-create` | Create a role. | Defaults to zero permissions; optional permissions must pass the safe allow-list. |
| `/role-rename` | Rename a selected role. | Requires Matador Admin or Manage roles. |
| `/role-delete` | Delete a selected role. | Requires Matador Admin or Manage roles and `confirm=true`. |
| `/role-assign` | Assign a role to a selected member. | Requires Matador Admin or Manage roles. |
| `/role-remove` | Remove a role from a selected member. | Requires Matador Admin or Manage roles. |

The catalogue is assembled only by `commands/registry.py`. Each feature module exposes one registration function, and the registry includes only modules with working handlers and tests. Do not register a feature a second time from `app.py`.

## Embed-card editor

Run `/embed` to open a Matador form. The current form accepts:

| Field | Rule |
| --- | --- |
| Title | Required; 1–256 characters. |
| Description | Optional; up to 4,000 characters. |
| Colour | Optional six-digit hexadecimal value; defaults to `#8b5cf6`. |
| Field name | Optional; up to 256 characters. |
| Field value | Optional; up to 1,000 characters. |

A field name and field value must either both be provided or both be empty. A title and at least a description or one complete field are required.

The publisher uses Matador's documented `cards` payload with `title`, `text`, `color` and `fields`. It does not use Discord embed builders or Discord message payloads. The card is sent to the channel where the form was opened. If the interaction has no channel context, the command declines to publish.

## Role-management permissions

Role commands check the Matador permission mask from the raw interaction context. The relevant permission masks are:

| Permission | Bit index | Decimal mask |
| --- | ---: | ---: |
| Admin | 0 | 1 |
| Manage roles | 2 | 4 |

Only Admin or Manage roles is sufficient for these commands. The handler also requires a server ID. If the server ID or a recognised permission mask is missing, invalid or absent, the operation is denied and no change is made.

The pinned community SDK exposes raw interaction data but does not formally specify the server and permission context fields used by this implementation. The command therefore fails closed. Verify the exact payload in the configured test server before depending on role management in production. Matador's API remains the final authority and may reject a change if the bot lacks its own permissions or the required role hierarchy.

### Safe permissions for newly created roles

New roles receive a permission mask of `0` unless an optional mask is supplied. The optional mask may contain only these Matador bit positions:

`4, 10, 11, 14, 15, 16, 18, 19, 20, 21, 22`

The corresponding combined decimal mask is `8244240`.

The allow-list excludes Admin, Manage server, Manage roles, unmapped bit 12 and every unlisted bit. Negative values, booleans, malformed values and masks containing any restricted bit are rejected. This is a conservative role-creation policy, not a Matador-native permission category.

Never copy Discord permission constants or numbers into this implementation.

## Implementation boundaries

1. Use Matador's `Bot`, `Interaction`, forms, menus, buttons and native resources.
2. Do not import Discord.js, Discord.py, Discord payload builders, Discord permission constants or Discord storage.
3. Keep Matator command names and component IDs in the Matator namespace.
4. Validate every command option and submitted component value on the server.
5. Check caller permissions before modifying server resources.
6. Acknowledge interactions within the SDK's response window. Use `wait()` followed by `edit()` for longer operations.
7. Scope any future configuration and persistence to the Matador server ID.
8. Add tests for registration uniqueness, input validation, permission checks and service behaviour before enabling a feature.

Ticket commands are not currently registered. They must be implemented as a Matator-native feature, not by copying the Discord handlers. Do not create a public channel as a fallback for a private ticket. Before enabling private ticket creation, verify the live interaction fields for the server and acting member; the SDK's public interface does not define those raw fields.

## Tests

Run the project checks from the repository root:

~~~bash
python -m compileall -q src tests
python -m unittest discover -s tests -v
~~~

Keep command registration scoped to `MATADOR_TEST_SERVER_ID` while developing. The Matador SDK replaces the application's registered command list when the bot starts, so do not enable global registration until the complete production catalogue is ready.
