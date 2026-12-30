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
/role-setup
/autorole-add role:New Member
/autorole-list
/counter-setup channel:#member-counter kind:members
/counter-remove channel:#member-counter
/welcome-setup channel:#welcome message:Welcome {user} to {server}!
/farewell-setup channel:#farewell message:{user_id} has left {server}.
/verification-setup channel:#rules role:Verified title:Community rules
/suggestion-setup channel:#suggestions
/suggest
/suggestion-review channel:#suggestions message_id:123456 status:accepted
/introduction-setup channel:#introductions
/introduce
/community-poll question:Which game next? choices:Chess | Trivia | Drawing hours:24
/community-event name:Game night starts:2030-01-03T18:00:00-05:00 ends:2030-01-03T20:00:00-05:00 place:General voice room
/community-announce channel:#announcements title:Weekend event message:Join us this Saturday.
/community-status
/import
```

These are examples of the registered command names and option labels. Select members and roles using Matador's native pickers. `/embed` opens a compact sequence of private forms and preview buttons; `/import` opens a source-details form and a confirmation preview. The commands do not accept their full content inline. The complete walkthroughs and translations are in [EXAMPLES.md](EXAMPLES.md).

## Command catalogue

| Command | Purpose | Access and safeguards |
| --- | --- | --- |
| `/ping` | Check whether the bot responds. | Private reply. |
| `/about` | Describe this Matator instance. | Confirms that its runtime, commands and data are separate from the Discord bot. |
| `/help` | List the registered commands. | Updated with the central command registry. |
| `/status` | Show whether the process is online and its uptime. | Does not expose host details or internal process information. |
| `/embed` | Open the compact embed-card wizard. | Uses short private steps and a preview; nothing is published until the user selects Publish card. |
| `/welcome-setup` / `/welcome-disable` | Configure or disable new-member greetings. | Requires Matador Admin or Manage server. Template placeholders: `{user}`, `{user_id}`, `{server}`. |
| `/farewell-setup` / `/farewell-disable` | Configure or disable departure messages. | Requires Matador Admin or Manage server. The leave event supplies a user ID, not a full member profile. |
| `/verification-setup` / `/verification-disable` | Publish or disable a rules card with a verification button. | Requires Matador Admin or Manage server. The assigned role must not have Admin, Manage server or Manage roles. |
| `/suggestion-setup` / `/suggestion-disable` | Configure or disable the suggestions channel. | Requires Matador Admin or Manage server. |
| `/suggest` | Submit a suggestion through a private form. | Publishes a suggestion card with one vote per member; members can change or remove their vote. |
| `/suggestion-review` | Accept, decline or reopen a suggestion. | Requires Matador Admin or Manage server and the suggestion's channel/message ID. |
| `/introduction-setup` / `/introduction-disable` | Configure or disable member introductions. | Requires Matador Admin or Manage server. |
| `/introduce` | Publish a member introduction through a private form. | Requires an introduction channel to be configured. |
| `/community-poll` | Publish a native Matator poll. | Run it in a server channel; 2–10 unique choices, duration 1–168 hours. |
| `/community-event` | Create a planned Matator server event. | Requires Matador Admin or Manage server. Start/end times must include a UTC offset and be in the future. |
| `/community-announce` | Publish an announcement card. | Requires Matador Admin or Manage server; destination must be a channel in the current server. |
| `/community-status` | Show configured community features. | Private server-scoped status. |
| `/role-create` | Create a role. | Defaults to zero permissions; optional permissions must pass the safe allow-list. |
| `/role-rename` | Rename a selected role. | Requires Matador Admin or Manage roles. |
| `/role-delete` | Delete a selected role. | Requires Matador Admin or Manage roles and `confirm=true`. |
| `/role-assign` | Assign a role to a selected member. | Requires Matador Admin or Manage roles. |
| `/role-remove` | Remove a role from a selected member. | Requires Matador Admin or Manage roles. |
| `/role-setup` | Create a message-based emoji reaction-role panel. | Requires Matador Admin or Manage roles. Supports up to 15 Unicode emoji mappings. Automated roles with Admin, Manage server or Manage roles are excluded. |
| `/autorole-add` | Add a role to the automatic join-role list. | Applies only to future members. Requires Matador Admin or Manage roles. Privileged roles are excluded. |
| `/autorole-remove` | Remove a role from the automatic join-role list. | Existing members keep the role; only future assignments stop. |
| `/autorole-list` | List automatic join roles. | Private response. |
| `/counter-setup` | Turn an existing channel into a live count label. | Requires Matador Admin or Manage server. Supports `members`, `channels` and `roles`; member totals require the Matador **Server members** bot setting. |
| `/counter-remove` | Stop a channel counter and restore its previous name. | Requires Matador Admin or Manage server. Only removes the counter configuration for the selected channel. |
| `/import` | Import Discord channels, categories and roles. | Caller needs Matator Admin; Bixie must be in the source Discord server with Administrator. Channel-specific permission overwrites are not copied. A private preview requires confirmation. |

The catalogue is assembled only by `commands/registry.py`. Each feature module exposes one registration function, and the registry includes only modules with working handlers and tests. Do not register a feature a second time from `app.py`.

**Important:** the slash command name is the exact identifier Matador registers. Spanish translations in the examples guide help people understand the action; they do not create alternate command names such as `/crear-rol`.

## Embed-card editor

Run `/embed` in the channel where the card should appear. Instead of one tall form, the editor asks for one small item at a time:

1. Enter the title.
2. Enter the description in its own text box.
3. Review the preview. Use the buttons to edit the title or description, choose a colour, add or edit one field, publish, or cancel.

The title is required and may contain 1–256 characters. The description is optional and may contain up to 4,000 characters. The colour defaults to `#8b5cf6`; a custom value must be a six-digit hexadecimal colour. A field name may contain up to 256 characters and its value up to 1,000 characters. Add a description or a complete field before publishing.

Each form is private and contains only one short input (the field editor separates its name and value too). The preview is private and bound to the person and channel that started the draft. Drafts expire after 15 minutes and are discarded when the process restarts. Nothing is published until **Publish card** is selected.

The publisher uses Matador's documented `cards` payload with `title`, `text`, `color` and `fields`. It does not use Discord embed builders or Discord message payloads.

## Community system

Community settings and records are stored separately from Discord under `$MATATOR_HOME/.state/community.json`, grouped by Matator server ID.

### Welcome and farewell messages

Configure a channel and message:

```text
/welcome-setup channel:#welcome message:Welcome {user} to {server}!
/farewell-setup channel:#farewell message:{user_id} has left {server}.
```

The welcome event can fill in `{user}`, `{user_id}` and `{server}`. The member-leave event only supplies the user ID to the bot, so farewell messages use `{user_id}` as the reliable identity placeholder. Disable either feature with `/welcome-disable` or `/farewell-disable`.

### Rules and verification

Publish a rules card:

```text
/verification-setup channel:#rules role:Verified title:Community rules
```

The command then opens a separate private long-text form for the rules, avoiding a long command parameter. The card includes an **I agree · Verify** button. When a member selects it, Bixie assigns the configured safe role. Use `/verification-disable` to stop the old panel from assigning roles.

**Access-control warning:** the button itself only assigns a role. It does not create private channels or change channel permissions. To use it as a gate, configure the relevant Matator channel permissions so only verified members can see the member areas. Review those permissions in Matator before opening the server.

### Suggestions and moderation decisions

Configure a destination and let members submit privately:

```text
/suggestion-setup channel:#suggestions
/suggest
/suggestion-review channel:#suggestions message_id:123456 status:accepted
```

The suggestion is posted as a card with upvote/downvote buttons. Each member has one vote per suggestion and can change or remove it. A moderator can set the status to `accepted`, `declined` or `open`; closed suggestions have their voting buttons removed. The message ID is returned by Matator and is the `message_id` option for review. Use `/suggestion-disable` to stop new submissions without deleting the existing cards.

### Member introductions

```text
/introduction-setup channel:#introductions
/introduce
```

The member receives a private text form. Bixie publishes the response as a card in the configured channel. Use `/introduction-disable` to stop new introductions.

### Polls, events and announcements

Create a native Matator poll:

```text
/community-poll question:Which game next? choices:Chess | Trivia | Drawing hours:24
```

Choices are separated by `|`; enter 2–10 unique choices. Poll duration is 1–168 hours (24 by default).

Create a planned server event:

```text
/community-event name:Game night starts:2030-01-03T18:00:00-05:00 ends:2030-01-03T20:00:00-05:00 place:General voice room
```

Start and end times must be ISO 8601 values with an explicit UTC offset, such as `-05:00` or `+00:00`. The start must be in the future and the end must be later.

Publish an announcement card:

```text
/community-announce channel:#announcements title:Weekend event message:Join us this Saturday.
/community-status
```

The first command sends an announcement to the selected channel; the second privately reports which community features are configured in the current server.

All community configuration commands require Matador Admin or Manage server. Member actions such as `/suggest` and `/introduce` are available to regular members when the corresponding feature is configured. Verification roles are filtered to exclude Admin, Manage server and Manage roles.

Community features depend on the Matador Gateway and the permissions granted to the bot. Welcome/farewell events, suggestion buttons, and the event-creation endpoint must still be confirmed in the live Matador server after deployment.

## Reaction roles, autoroles and counters

### Emoji reaction-role panels

Run `/role-setup` in the channel where the panel should be published. Choose a role from the native role picker, enter one Unicode emoji, and repeat for up to 15 roles. The private preview lets you add more roles or publish the panel.

When published, Bixie posts a normal Matator message and adds each configured emoji as a starter reaction. A member adding a reaction receives its mapped role; removing that reaction removes the mapped role. The message ID, channel, server, emoji and role mapping are saved in `$MATATOR_HOME/.state/role-setup.json`, so the panel continues working after a process restart. If Matador declines one of the starter reactions, the text mapping remains available and a member can add that emoji manually.

The current builder accepts Unicode emoji only. Custom server emoji are not accepted by this first version. A role is excluded from the picker if its permissions include Admin, Manage server or Manage roles. This prevents an ordinary reaction from granting elevated server control. Matador still applies its own role hierarchy and bot permission checks when Bixie assigns the role.

### Automatic join roles

Use `/autorole-add role:New Member` to add an existing role to the join-role list. New members receive the configured roles when Matator sends `MEMBER_JOIN`. Use `/autorole-remove role:New Member` to stop future assignments, or `/autorole-list` to view the current configuration.

Autoroles affect members who join after they are configured; they do not backfill roles to people already in the server. Roles with Admin, Manage server or Manage roles are excluded from automated assignment. The configuration is saved per Matator server in the same role-setup state file.

### Live channel counters

Run `/counter-setup channel:#member-counter kind:members` to rename an existing channel into a count label. The accepted kinds are:

| Kind | Example channel name | Update events |
| --- | --- | --- |
| `members` | `👥 Members: 123` | Member join, leave and member updates |
| `channels` | `💬 Channels: 18` | Channel create/delete and server updates |
| `roles` | `🎭 Roles: 12` | Server updates |

The counter uses the Matator Gateway cache and only renames the selected channel; it does not create or delete channels. `/counter-remove channel:#member-counter` removes the counter mapping and restores the channel's name from before it was configured.

**Member-counter requirement:** enable **Server members** in the Matador developer portal for this bot, then restart Bixie Matator. Without it, the SDK exposes only the bot in the member list, so a complete member count cannot be calculated. The member counter refuses to start rather than display a misleading number. Channel and role counters do not depend on this setting.

Reaction-role and autorole commands require Matador Admin or Manage roles from the invoking member. Counter commands require Matador Admin or Manage server because they rename channels. The bot itself must also be allowed to assign the selected roles or rename the selected channel. Matador's API and role hierarchy remain authoritative.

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

The command then shows a private preview of the categories, channels, roles and role colours. It states clearly that channel-specific permission overwrites will not be copied. Nothing changes until the user confirms. The preview expires after ten minutes.

### What is copied and reconciled

- Supported text, voice, category, announcement, stage, forum and media channel types. Media channels are converted to Matator forum channels.
- Non-managed roles, excluding Discord's `@everyone` role.
- Supported role-level permission bits and role RGB colours.
- Role order, channel order and channel-to-category parent relationships.

The permission translator maps only named permissions documented by Matador. Examples include Discord Administrator to Matator Admin, Manage Roles to Matator Manage roles, View Channel to Matator View channel, and Moderate Members to Matator Time out members. Unsupported Discord permission bits are omitted and counted in the result. Matator bit 12 remains unmapped and is never used.

### Re-running /import

The importer keeps a local source-ID to destination-ID manifest at `$MATATOR_HOME/.state/discord-imports.json`. It is scoped by both destination Matator server ID and source Discord server ID. On a later run, linked roles and channels are edited/reordered in place. They are not created again. A partially completed import resumes by creating only channels whose source IDs have no saved, live destination IDs. If a linked resource has been deleted, it is reported as missing rather than silently duplicating it.

The previous importer release did not save this mapping. On the first run after upgrading, Bixie therefore attempts a one-time adoption of existing roles when a majority match uniquely by exact name and translated permission mask. Adopted roles are updated in place and their order is corrected. Unmatched roles are reported and are not recreated during this reconciliation run. This migration is intentionally conservative: ambiguous or unmatched role names are not guessed. The first run on a genuinely empty destination still creates the roles and channels normally.

Role ordering uses Matador's role reorder operation with the highest Discord role position first, followed by lower roles. Channel ordering uses Matador's channel reorder operation with each channel's translated `parent_id`, so child channels are placed under the correct imported category. Unrelated destination roles and channels are retained; the importer does not delete them.

### Channel permissions

Channel-specific permission overwrites are intentionally **not imported**. This includes category overwrites, channel overwrites, `@everyone` overrides, role-specific channel rules and member-specific exceptions. The importer does not call `channels.set_overwrite`, and a permission failure can no longer cause a channel or category to be deleted.

Newly created channels and categories use Matador's own default access settings. Existing destination channels are only renamed and reordered; their current permissions are left untouched. Role-level permissions are still translated and applied to imported roles.

A channel that was private or staff-only in Discord may not remain private in Matador. Review destination access in Matador before opening the server or inviting members, then adjust permissions directly in Matador where needed.

### What is not copied

- Members and their role assignments, messages, threads or message history.
- All channel-specific permission overwrites, including category, channel, `@everyone`, role and member overrides.
- Discord role icons, channel topics, channel slow mode, member limits and other platform-specific settings not supported by the pinned Matator SDK.

Matador's API remains authoritative. Role and channel reorder operations use the SDK's `roles.reorder` and `channels.reorder` methods; role changes use `roles.edit`, and channel name changes use `channels.edit`. The SDK/API reference documents these operations, but the final display order still needs confirmation in the configured live Matator test server. Channel-overwrite behaviour is intentionally outside this importer.

### Integration boundary

The Python process never receives the Discord bot token. Bixie Discord starts a localhost-only HTTP bridge, bound to `127.0.0.1`, with a random bearer token that changes on each Node process start. The bridge uses the already-authenticated Discord.js client to validate the invite, guild membership, Administrator permission and source structure. It returns only the import snapshot, not messages, members or credentials.

If the local bridge is unavailable, `/import` stops and reports the problem. It never falls back to a public Discord API endpoint or asks for a Discord token.

## SDK behaviour and API boundaries

Bixie Matator uses the asynchronous `matador-chat` client. The library provides a `Bot` client, command decorators, Gateway event handlers, interaction helpers and resource groups. These upstream capabilities must not be mistaken for features currently registered by Bixie Matator. The command catalogue above is the source of truth for Bixie's current commands.

The upstream SDK documents that starting a bot with command definitions replaces the application's complete command list. Keep `MATADOR_TEST_SERVER_ID` set during development and do not start an incomplete command catalogue against the production application. Only enable global registration after reviewing the complete list.

Acknowledge interactions within the SDK response window. For longer tasks, call `interaction.wait()` before performing the operation and finish with `interaction.edit()`. Use private responses for sensitive confirmations. Validate all submitted values again in the handler; native forms and selectors are not authorisation boundaries.

The SDK's `ApiError` exposes an HTTP status, an optional code and a message. Treat permission and authentication errors as failures, check the bot's access and role hierarchy, and respect rate-limit responses instead of retrying an action blindly. Use the external OpenAPI specification to verify any route or field not covered by the pinned SDK reference.

The dependency is constrained to `matador-chat>=0.5.0,<0.6.0` so the importer can use the Gateway cache introduced in the 0.5 series. Check the pinned dependency and compatibility tests before adopting a newer SDK release. Bixie Matator does not currently implement every upstream SDK feature, including optional voice, OAuth, sharding or normal-user account automation.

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
