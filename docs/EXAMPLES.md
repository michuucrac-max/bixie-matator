# Bixie Matator: command examples and quick translations

> **UNOFFICIAL COMMUNITY DOCUMENTATION.** Bixie Matator is an independent community project. It is not made, published, approved, endorsed, operated or supported by Matador or its team. The `matador-chat` Python library is also unofficial. A member calling either project official does not create an affiliation.

This guide explains the commands that are actually registered by this repository. It is written in English; the Spanish column below translates each command's purpose for readers, but it does not create Spanish aliases.

## 1. Before using commands

Matator commands are Matador application commands and start with `/`. They are not Discord prefix commands. Type the command name exactly as shown in the Matador command picker, then choose the options in the interface.

**Important:** command names such as `/role-create` and `/role-assign` are fixed identifiers. The Spanish translations below are explanations only. Typing `/crear-rol` will not call `/role-create`.

## 2. Command list and Spanish meanings

| Exact Matator command | Meaning in Spanish | What it does |
| --- | --- | --- |
| `/ping` | Comprobar si responde | Sends a private reply confirming that Bixie is responding. |
| `/about` | Información sobre esta instancia | Explains that Bixie Matator is separate from the Discord bot. |
| `/help` | Ayuda / lista de comandos | Shows the registered Matator commands. |
| `/status` | Estado del proceso | Shows whether this Matator process is online and its uptime. |
| `/embed` | Crear una tarjeta | Opens a compact step-by-step editor with a private preview and buttons to edit or publish. |
| `/welcome-setup` / `/welcome-disable` | Bienvenida | Configures or disables new-member greetings. |
| `/farewell-setup` / `/farewell-disable` | Despedidas | Configures or disables member-departure messages. |
| `/verification-setup` / `/verification-disable` | Reglas y verificación | Publishes or disables a rules card with a role-assignment button. |
| `/suggestion-setup` / `/suggestion-disable` | Sugerencias | Configures or disables the community suggestions channel. |
| `/suggest` | Enviar sugerencia | Opens a private form and publishes a card with voting buttons. |
| `/suggestion-review` | Revisar sugerencia | Lets moderators accept, decline or reopen a suggestion. |
| `/introduction-setup` / `/introduction-disable` | Presentaciones | Configures or disables the introduction channel. |
| `/introduce` | Presentarse | Opens a private form and publishes a member introduction. |
| `/community-poll` | Encuesta | Publishes a native Matator poll. |
| `/community-event` | Evento | Creates a planned Matator server event. |
| `/community-announce` | Anuncio | Publishes an announcement card. |
| `/community-status` | Estado de comunidad | Shows which community modules are configured. |
| `/role-create` | Crear un rol | Creates a role. It receives no permissions by default. |
| `/role-rename` | Cambiar el nombre de un rol | Renames a selected role. |
| `/role-delete` | Eliminar un rol | Deletes a selected role only when `confirm` is set to `true`. |
| `/role-assign` | Asignar un rol | Adds a selected role to a selected member. |
| `/role-remove` | Quitar un rol | Removes a selected role from a selected member. |
| `/role-setup` | Panel de roles por reacción | Builds a message with Unicode emoji reactions that grant/remove mapped roles. |
| `/autorole-add` | Añadir autorol | Gives the selected role to members who join from now on. |
| `/autorole-remove` | Quitar autorol | Stops future automatic role assignments. |
| `/autorole-list` | Listar autoroles | Shows configured automatic join roles. |
| `/counter-setup` | Crear contador | Renames an existing channel to show a live member, channel or role count. |
| `/counter-remove` | Quitar contador | Stops a counter and restores the channel's previous name. |
| `/import` | Importar la estructura de Discord | Imports supported roles, channels and categories from a verified Discord server; channel permission overwrites are not copied. |

These names come from the current command registry. A feature that appears in a roadmap, another bot or the upstream SDK is not automatically a Bixie Matator command.

## 3. Quick checks

### Is Bixie responding?

Run:

```text
/ping
```

The reply is private and should say that Bixie is responding on Matador. This checks the command path; it does not test every API feature or your whole internet connection. One pong at a time.

### What is this bot?

```text
/about
```

This explains that Bixie on Matador has a separate runtime, command registry and data boundary from the Discord bot.

### Which commands are available?

```text
/help
```

The response is private. It lists the commands currently registered by this application.

### Is the Matator process online?

```text
/status
```

The response includes process uptime. It does not reveal the host name, file paths, environment variables or private runtime details.

## 4. Create an embed card

Run `/embed` in the channel where the card should appear. The editor deliberately avoids one tall form: it opens a short private form for the title, then a separate short text box for the description. The private preview then offers buttons to edit the title or description, choose a colour, add or edit a field, publish, or cancel.

Suggested values:

| Step | Example |
| --- | --- |
| Title | `Community information` |
| Description | `Welcome! Read the rules before posting and ask a moderator if you need help.` |
| Colour | `#8B5CF6` |
| Field name | `Need help?` |
| Field value | `Use /help to see the available Bixie Matator commands.` |

The title is required (1–256 characters). The description is optional (up to 4,000 characters). The default colour is `#8b5cf6`; a custom colour must be six-digit hexadecimal. A field name and value must be entered together; their limits are 256 and 1,000 characters respectively. Add a description or a complete field before publishing.

The draft belongs to the person and channel that started it, expires after 15 minutes, and is discarded if the process restarts. Nothing is posted until **Publish card** is selected.

**Tiny warning:** this is not a Discord embed builder. Matador receives its own native `cards` payload. A Discord embed JSON copied from another project is not guaranteed to work here.

## 5. Manage roles

Every role-management command requires the caller to have Matador **Admin** or **Manage roles** in the destination server. The bot must also have enough permission and role hierarchy to perform the requested operation.

### Create a role

```text
/role-create name:Community Helper
```

The `name` option is required. New roles get permission mask `0` by default, which means no permissions are granted by this command.

The optional `permissions` option is a Matador permission bitmask, not a Discord permission number. This implementation accepts only the conservative allow-list with bit positions `4, 10, 11, 14, 15, 16, 18, 19, 20, 21, 22` (combined decimal mask `8244240`). Restricted, negative, malformed and unmapped values are rejected.

**Recommended:** create the role with no permissions, then review its permissions in Matador's own controls. Do not paste a Discord permission integer here. Permission numbers are not portable between platforms.

### Rename a role

```text
/role-rename role:Community Helper name:Community Support
```

Choose the existing role in the `role` selector and enter the new name in `name`. Role names must contain 1–100 characters.

### Assign a role

```text
/role-assign person:@ExampleMember role:Community Helper
```

Choose a member in `person` and a role in `role`. The command adds the role to that member in the current Matador server.

### Remove a role from a member

```text
/role-remove person:@ExampleMember role:Community Helper
```

This removes the selected role from the selected member. It does not delete the role itself.

### Delete a role

```text
/role-delete role:Old Event Role confirm:true
```

Select the role and set `confirm` to `true`. The command refuses to delete a role unless confirmation is explicitly supplied.

**Pause before confirming:** deleting a role is not the same as removing it from one member. Check the selected role carefully. The confirmation flag is not decorative.

### Role permission reference

| Matador permission | Bit index | Decimal mask |
| --- | ---: | ---: |
| Admin | 0 | 1 |
| Manage roles | 2 | 4 |

Admin or Manage roles is sufficient for the caller-side check. Missing or unrecognised permission context is denied. Matador's API still makes the final decision and can reject an operation because of the bot's own permissions or role hierarchy.

## 6. Community features

These settings belong to the current Matator server. They are stored under `$MATATOR_HOME/.state/community.json`; they do not share configuration with the Discord bot.

### Welcome and farewell

Set up a greeting:

```text
/welcome-setup channel:#welcome message:Welcome {user} to {server}!
```

Available welcome placeholders are `{user}`, `{user_id}` and `{server}`.

A departure message can be configured separately:

```text
/farewell-setup channel:#farewell message:{user_id} has left {server}.
```

Matator's member-leave event supplies the user ID rather than a complete member profile, so `{user_id}` is the reliable departure placeholder. Turn either feature off with `/welcome-disable` or `/farewell-disable`.

### Rules and verification

Publish a rules card with a verification button:

```text
/verification-setup channel:#rules role:Verified title:Community rules
```

Bixie then opens a separate private long-text form for the rules (1–3,500 characters). The command stays short, while the rules text is collected on its own screen.

Members who select **I agree · Verify** receive the configured role. To disable the active panel:

```text
/verification-disable
```

**Important:** the button assigns a role; it does not itself hide channels or modify channel permissions. To make verification a real access gate, configure the member-area permissions in Matator so only the verified role can see those channels. Check the result before inviting everyone. Admin, Manage server and Manage roles roles cannot be used as verification rewards.

### Suggestions

Set the destination and invite members to submit:

```text
/suggestion-setup channel:#suggestions
/suggest
```

The suggestion is entered in a private form, then posted as a card with 👍 and 👎 buttons. A member can change their vote or press the same choice again to remove it.

Moderators can review a suggestion using its message ID:

```text
/suggestion-review channel:#suggestions message_id:123456 status:accepted
```

The supported statuses are `accepted`, `declined` and `open`. Accepted and declined cards lose their voting buttons. Use `/suggestion-disable` to stop new submissions; existing suggestions stay in the channel.

### Introductions

```text
/introduction-setup channel:#introductions
/introduce
```

Members submit an introduction through a private form. Bixie publishes it as a card in the configured channel. Use `/introduction-disable` to stop new posts.

### Polls

```text
/community-poll question:Which game next? choices:Chess | Trivia | Drawing hours:24
```

Separate the choices with `|`. Use 2–10 unique choices, each up to 100 characters. The duration must be 1–168 hours; 24 hours is the default. This uses Matator's native poll message field.

### Scheduled events

```text
/community-event name:Game night starts:2030-01-03T18:00:00-05:00 ends:2030-01-03T20:00:00-05:00 place:General voice room
```

Both date/time values must include a UTC offset, such as `-05:00` or `+00:00`. The start must be in the future, and the end must be later. This creates a planned Matator server event.

### Announcements and configuration overview

```text
/community-announce channel:#announcements title:Weekend event message:Join us this Saturday.
/community-status
```

The announcement is published as a card. The status command privately lists whether welcome, farewell, verification, suggestions and introductions are configured.

Community configuration requires Matator Admin or Manage server. Member commands such as `/suggest` and `/introduce` are available to regular members after the relevant destination is configured.

## 7. Reaction roles, autoroles and counters

These features use Matator's own Gateway events and role/member resources. They are separate from the Discord bot's reaction-role and autorole configuration.

### Build a reaction-role panel

Run `/role-setup` in the channel where you want the panel to appear. The private wizard shows the server's available roles. Select one, enter a Unicode emoji, then add another role or publish the preview.

Example panel:

```text
React with the emoji beside a role to receive it.
Remove your reaction to remove the role.

🎮  Games
🎨  Artists
🌸  Community
```

Members who add 🎮 receive the Games role. When they remove that reaction, Bixie removes the mapped role. Bixie stores the panel's server, channel, message and role mappings under `$MATATOR_HOME/.state/role-setup.json`, so it can continue processing the panel after restart.

The builder supports up to 15 roles and accepts Unicode emoji such as 🎮, 🌸, 👩‍💻 or 🇨🇴. Custom server emoji are not supported by this first version. Elevated roles with Admin, Manage server or Manage roles permissions are intentionally hidden from the picker. This prevents a public reaction from granting server administration rights.

### Set up automatic join roles

Add a role:

```text
/autorole-add role:New Member
```

Now members who join from this point onwards receive that role. To stop future assignments:

```text
/autorole-remove role:New Member
```

See the current configuration:

```text
/autorole-list
```

Autoroles do not retroactively assign roles to people who are already members. They only apply to new `MEMBER_JOIN` events. Elevated roles are excluded.

### Add a live count to a channel name

Choose an existing channel and a counter type:

```text
/counter-setup channel:#member-counter kind:members
/counter-setup channel:#channel-counter kind:channels
/counter-setup channel:#role-counter kind:roles
```

The selected channel is renamed to a count label, for example `👥 Members: 123`, `💬 Channels: 18` or `🎭 Roles: 12`. Bixie updates the name when the corresponding Matator Gateway event changes the cached count.

To stop a counter and restore the channel's previous name:

```text
/counter-remove channel:#member-counter
```

**Important member-count setting:** open the Matador developer portal, enable **Server members** for the bot, and restart Bixie Matator before setting up a member counter. Without that setting Matator only sends the bot in its member list, so Bixie refuses to create a misleading count. Channel and role counters do not require this setting.

Reaction-role and autorole commands require Matador Admin or Manage roles. Counter commands require Matador Admin or Manage server, because they rename channels. The bot itself must have permission and role hierarchy to make the requested change. The counter feature renames an existing channel; it does not create or delete channels.

## 8. Import a Discord server structure

Run `/import` **inside the Matador server that should receive the new structure**. The caller needs Matador **Admin** in that destination.

### Walk-through

1. Run `/import` in the destination Matador server.
2. Enter a Discord invite URL and the matching Discord server ID in the form.
3. Bixie's separate Discord process checks that the invite resolves to that exact server, that Bixie is already a member of the source server, and that Bixie has Discord Administrator there.
4. Review the private preview. It lists categories, channels, roles and role colours, and warns that channel permissions are not copied.
5. Select **Import structure** only after checking that the destination is correct. Select **Cancel** to stop without creating anything.

The preview is private, expires after ten minutes, is bound to the Matador destination where it was created, and is invalidated if the source structure changes before confirmation. The confirmation token is consumed before the import begins, preventing a double-click from starting the same preview twice.

### What the import brings across

- Supported text, voice, category, announcement, stage, forum and media channel types. Discord media channels are converted to Matador forum channels.
- Non-managed roles, excluding Discord's `@everyone` role.
- Supported role permission bits translated by permission name into Matador's permission bit positions.
- Role colours, when Matador accepts the optional colour field.

### What it does not import

- Members or their role assignments.
- Messages, message history or threads.
- All channel-specific permission overwrites. New channels use Matador defaults; existing destination channel permissions are left unchanged.
- Unsupported Discord permission bits, role icons, channel topics, slow mode, member limits or exact numeric positions.

### Critical import warnings

- **It adds resources; it does not merge or replace them.** Existing Matador roles and channels are not deleted. Running the same import again can create duplicates.
- Unsupported permission bits are omitted and counted. The importer does not guess permission equivalents.
- Channel permissions are not copied. Review imported channels in Matador before opening the server; a private Discord channel may use Matador's default access after import.
- Optional role colours and category-parent fields are not guaranteed by the pinned SDK. The importer reports when Matador declines them.
- The Discord bot token never enters the Python process. The Discord side sends a bounded snapshot through a bridge bound to `127.0.0.1`; never paste a Discord token into the Matator form.

**Before you confirm:** check the server name, server ID, destination and preview counts. The preview is the last easy checkpoint before new resources are created.

## 9. Matator commands vs Discord controls

These are two separate command systems. Do not run the Discord control commands in Matador, and do not expect Matator slash commands to control the Discord process.

| Command | Where it runs | Who can use it | Purpose |
| --- | --- | --- | --- |
| `b;ejecutar matator` | Bixie's Discord server | Verified Bixie developers | Starts the separate Matator process. |
| `b;reload matator` | Bixie's Discord server | Verified Bixie developers | Stops Matator, updates its repository from `main`, refreshes its isolated dependencies and restarts it. |
| `b;apagar matator` | Bixie's Discord server | Verified Bixie developers | Stops Matator only; the Discord bot remains online. |

Those three commands belong to the Discord control layer. They are not part of the Matador application command catalogue.

## 10. Important rules to remember

1. **Command registration replaces the full list.** The upstream SDK replaces the application's complete command list when a bot with commands starts. Do not start a partial development catalogue against the production application.
2. **Use a test server.** Keep `MATADOR_TEST_SERVER_ID` set during development. Global registration is blocked by default and requires an explicit `MATADOR_ALLOW_GLOBAL_COMMANDS=true` setting after the full catalogue has been reviewed.
3. **Keep tokens secret.** `MATADOR_TOKEN` and the Discord `TOKEN` are separate credentials. Never put a Discord token in Matator, commit tokens or print them in logs.
4. **Check the platform context.** Role commands need a recognised Matador server ID and caller permission mask. If that data is missing or unknown, the command denies the operation.
5. **Use Matador permissions.** Never copy Discord permission numbers into a Matador role or overwrite.
6. **Do not assume every upstream SDK feature exists here.** Bixie Matator currently registers only the commands listed in this guide. Voice, OAuth, sharding and other upstream features are not automatically Bixie features.
7. **Keep the projects separate.** Matator has its own Python process, command registry, dependencies and server resources. Discord commands, storage and payloads remain in the Discord repository.

## 11. Troubleshooting

| Problem | What to check |
| --- | --- |
| A slash command is missing | Confirm the bot is running, the command is in `commands/registry.py`, and the app has the complete command list registered for the right test server. |
| `/embed` opens but does not publish | Run it inside a server channel, complete both optional field inputs or leave both blank, and check that the bot can send messages there. |
| A role command says permission is missing | Check the caller's Matador Admin or Manage roles permission, the server context and the bot's own role hierarchy. |
| `/role-create` rejects a permissions value | Use the default (zero permissions) or review the documented Matador allow-list. Discord permission integers are not accepted. |
| `/import` cannot verify the source | Check that the invite is valid and matches the entered server ID, and that Bixie is already a Discord member with Administrator permission in the source server. |
| `/import` cannot show a preview | Check that the caller has Matador Admin in the destination and that the private localhost bridge is running. |
| An import reports skipped channels or permissions | Review the result summary. Unsupported or unsafe rules are deliberately skipped rather than guessed. |
| A role operation is rejected by Matador | Check the bot's permissions and role hierarchy. A caller's permission to invoke the command does not automatically grant the bot permission to perform it. |

## 12. A small note about humour

If `/ping` replies, Bixie is awake. That does not mean the API is having a good day. If `/status` shows uptime, it is not a promise that every feature is healthy. And if `/role-delete` asks for confirmation, it is not being dramatic: it is trying to save you from a very avoidable afternoon.

For the full upstream SDK/API links and the dependency compatibility note, see the [external reference guide](https://github.com/michuucrac-max/bixie-web/blob/main/docs/MATADOR_EXTERNAL_REFERENCE.md).