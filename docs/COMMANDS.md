# Matator command reference

Bixie Matator is an independent, unofficial community implementation. It is not made, published, approved, endorsed, operated or supported by Matador or its team. It is not a built-in platform feature or an official integration. If a server member says that it is official, that statement is incorrect; a member cannot confer official status or establish an affiliation.

This document describes commands currently registered in this repository; it is not a catalogue of every feature available on the Matador platform.

For copyable command examples, form walkthroughs, Spanish explanations and troubleshooting, see [EXAMPLES.md](EXAMPLES.md). The slash-command identifiers themselves remain in English; the Spanish entries are translations of their meaning, not aliases.

## External platform and SDK references

- [Python package on PyPI](https://pypi.org/project/matador-chat/)
- [Python library documentation](https://matador.bjarnos.dev/)
- [Python library source](https://github.com/Bjarnos/matador-chat/)
- [REST API documentation](https://matador.bjarnos.dev/api/)
- [REST API OpenAPI specification](https://matador.bjarnos.dev/api/openapi.json)
- [Matador-hosted Python integration page](http://matador.chat/i/python)
- [Expanded SDK/API and compatibility guide](https://github.com/michuucrac-max/bixie-web/blob/main/docs/MATADOR_EXTERNAL_REFERENCE.md)

The SDK and API references are maintained outside Bixie. Use the API documentation and OpenAPI schema for route details; do not infer HTTP routes or payload fields from SDK helper names. A platform-hosted Python integration listing does not indicate that this bot or its library is official.

## Quick command examples

```text
/ping
/status
/help
/embed
/role-create name:Community Helper
/role-rename role:Community Helper name:Community Support
/role-assign person:@ExampleMember role:Community Support
/role-remove person:@ExampleMember role:Community Support
/role-delete role:Old Event Role confirm:true
/import
```

These are examples of the registered command names and option labels. Select members and roles using Matador's native pickers. `/embed` and `/import` open forms; they are not one-line commands that accept the full form content inline. The complete walkthroughs and translations are in [EXAMPLES.md](EXAMPLES.md).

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
| `/import` | Import Discord channels, categories, roles and supported permissions. | Caller needs Matator Admin; Bixie must be in the source Discord server with Administrator. A private preview requires confirmation. |

The catalogue is assembled only by `commands/registry.py`. Each feature module exposes one registration function, and the registry includes only modules with working handlers and tests. Do not register a feature a second time from `app.py`.

**Important:** the slash command name is the exact identifier Matador registers. Spanish translations in the examples guide help people understand the action; they do not create alternate command names such as `/crear-rol`.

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

## Discord server importer

Run `/import` in the Matator server that should receive the structure. The caller needs the Matator Admin permission. The form requests a Discord invite URL and its server ID. Bixie's Node.js Discord process checks that:

1. The link is an official Discord invite and resolves to the supplied server ID.
2. Bixie is already a member of that Discord server.
3. Bixie has the Discord Administrator permission in that source server.

The command then shows a private preview of the categories, channels, roles, role colours and channel permission entries. Nothing changes until the user confirms. The preview expires after ten minutes.

### What is copied and reconciled

- Supported text, voice, category, announcement, stage, forum and media channel types. Media channels are converted to Matator forum channels.
- Non-managed roles, excluding Discord's `@everyone` role.
- Supported role-level permission bits and role RGB colours.
- Supported role-based channel permission overwrites and the source `@everyone` channel overwrite.
- Role order, channel order and channel-to-category parent relationships.

The permission translator maps only named permissions documented by Matador. Examples include Discord Administrator to Matator Admin, Manage Roles to Matator Manage roles, View Channel to Matator View channel, and Moderate Members to Matator Time out members. Unsupported Discord permission bits are omitted and counted in the result. Matator bit 12 remains unmapped and is never used.

### Re-running /import

The importer keeps a local source-ID to destination-ID manifest at `$MATATOR_HOME/.state/discord-imports.json`. It is scoped by both destination Matator server ID and source Discord server ID. On a later run, linked roles and channels are edited/reordered in place. They are not created again. A partially completed import resumes by creating only channels whose source IDs have no saved, live destination IDs. If a linked resource has been deleted, it is reported as missing rather than silently duplicating it.

The previous importer release did not save this mapping. On the first run after upgrading, Bixie therefore attempts a one-time adoption of existing roles when a majority match uniquely by exact name and translated permission mask. Adopted roles are updated in place and their order is corrected. Unmatched roles are reported and are not recreated during this reconciliation run. This migration is intentionally conservative: ambiguous or unmatched role names are not guessed. The first run on a genuinely empty destination still creates the roles and channels normally.

Role ordering uses Matador's role reorder operation with the highest Discord role position first, followed by lower roles. Channel ordering uses Matador's channel reorder operation with each channel's translated `parent_id`, so child channels are placed under the correct imported category. Unrelated destination roles and channels are retained; the importer does not delete them.

### Channel visibility and permissions

Discord's `@everyone` baseline can make a channel visible even when the channel itself has no `@everyone` overwrite. The importer reads the source `@everyone` role permission mask and derives an explicit Matator View channel allow/deny for every imported category and channel. Voice and stage channels also receive an explicit Connect allow/deny derived from the source baseline and overwrites. Category overwrites are merged into children before the channel reorder operation assigns their parent categories.

The adapter uses the destination Matator server ID as the default-role target for `channels.set_overwrite`. If Matator rejects the default-role access overwrite, the new channel is deleted rather than left with unknown visibility; if deletion also fails, the command reports the channel ID for manual review. Other server-wide `@everyone` base permission bits are not rewritten as a global Matator default-role permission set.

Member-specific overwrites cannot be recreated because members are not imported. Those entries are skipped, but the affected channel is retained; the affected View channel or Connect bits are denied to the default role, while successfully mapped role permissions remain. This is a conservative approximation rather than an exact recreation: individual member exceptions can still differ from Discord, and a channel may be more restrictive than its source. Review every channel with skipped member-specific entries before making it broadly visible or allowing members to connect.

### What is not copied

- Members and their role assignments, messages, threads or message history.
- Member-specific channel overwrites and other exceptions that refer to individual Discord users.
- Server-wide `@everyone` base permission bits other than the per-channel View channel visibility and voice/stage Connect access derived above.
- Discord role icons, channel topics, channel slow mode, member limits and other platform-specific settings not supported by the pinned Matator SDK.

Matador's API remains authoritative. Role and channel reorder operations use the SDK's `roles.reorder` and `channels.reorder` methods; role changes use `roles.edit`, and channel name changes use `channels.edit`. The SDK/API reference documents these operations, but the final display order and default-role overwrite behaviour still need confirmation in the configured live Matator test server.

### Integration boundary

The Python process never receives the Discord bot token. Bixie Discord starts a localhost-only HTTP bridge, bound to `127.0.0.1`, with a random bearer token that changes on each Node process start. The bridge uses the already-authenticated Discord.js client to validate the invite, guild membership, Administrator permission and source structure. It returns only the import snapshot, not messages, members or credentials.

If the local bridge is unavailable, `/import` stops and reports the problem. It never falls back to a public Discord API endpoint or asks for a Discord token.

## SDK behaviour and API boundaries

Bixie Matator uses the asynchronous `matador-chat` client. The library provides a `Bot` client, command decorators, Gateway event handlers, interaction helpers and resource groups. These upstream capabilities must not be mistaken for features currently registered by Bixie Matator. The command catalogue above is the source of truth for Bixie's current commands.

The upstream SDK documents that starting a bot with command definitions replaces the application's complete command list. Keep `MATADOR_TEST_SERVER_ID` set during development and do not start an incomplete command catalogue against the production application. Only enable global registration after reviewing the complete list.

Acknowledge interactions within the SDK response window. For longer tasks, call `interaction.wait()` before performing the operation and finish with `interaction.edit()`. Use private responses for sensitive confirmations. Validate all submitted values again in the handler; native forms and selectors are not authorisation boundaries.

The SDK's `ApiError` exposes an HTTP status, an optional code and a message. Treat permission and authentication errors as failures, check the bot's access and role hierarchy, and respect rate-limit responses instead of retrying an action blindly. Use the external OpenAPI specification to verify any route or field not covered by the pinned SDK reference.

The dependency currently remains constrained to `matador-chat>=0.1.1,<0.2.0`. The latest online docs may cover newer versions. Do not use newer SDK methods or expand the dependency range without a compatibility review and test run. Bixie Matator does not currently implement every upstream SDK feature, including optional voice, OAuth, sharding or normal-user account automation.

## Implementation boundaries

1. Use Matator's `Bot`, `Interaction`, forms, menus, buttons and native resources.
2. Keep the Discord API bridge inside the separate Node.js Discord repository; do not add Discord SDKs or credentials to Matator.
3. Do not import Discord.js, Discord.py, Discord payload builders, Discord permission constants or Discord storage into this repository.
4. Keep Matator command names and component IDs in the Matator namespace.
5. Validate every command option and submitted component value on the server.
6. Check caller permissions before modifying server resources.
7. Acknowledge interactions within the SDK's response window. Use `wait()` followed by `edit()` for longer operations.
8. Scope any future configuration and persistence to the Matator server ID.
9. Add tests for registration uniqueness, input validation, permission checks and service behaviour before enabling a feature.

Ticket commands are not currently registered. They must be implemented as a Matator-native feature, not by copying the Discord handlers. Do not create a public channel as a fallback for a private ticket. Before enabling private ticket creation, verify the live interaction fields for the server and acting member; the SDK's public interface does not define those raw fields.

## Tests

Run the project checks from the repository root:

~~~bash
python -m compileall -q src tests
python -m unittest discover -s tests -v
~~~

Keep command registration scoped to `MATADOR_TEST_SERVER_ID` while developing. The Matador SDK replaces the application's registered command list when the bot starts, so do not enable global registration until the complete production catalogue is ready.
