# Bixie Matator: command examples and quick translations

> **UNOFFICIAL COMMUNITY DOCUMENTATION.** Bixie Matator is an independent community project. It is not made, published, approved, endorsed, operated or supported by Matador or its team. The `matador-chat` Python library is also unofficial. A member calling either project official does not create an affiliation.

This guide explains commands registered by Matator. Action values use Discord-style English identifiers, while Spanish explanations and responses are preserved. The Discord and Matator command registries stay independent.

## Bixie Relay

```text
/bridge action:setup discord_invite:https://discord.gg/example discord_server_id:123456789012345678
/bridge action:status
/bridge action:disconnect
/babel
/babel message:Hello Babel shape:heart color:#8B5CF6
/voice-rooms action:setup
/voice-rooms action:status
/voice-rooms action:invite channel:#private-room member:@ExampleMember
/voice-rooms action:remove-member channel:#private-room member:@ExampleMember
/voice-rooms action:delete channel:#private-room
/voice-rooms action:disable
/giveaway action:start channel:#general prize:Community welcome kit minutes:60 winners:2
/giveaway action:list
/giveaway action:end message_id:abc123
/automessage action:add channel:#general phrase:hello response:Welcome {user} to {server}!
/automessage action:edit channel:#general phrase:hello response:Hello {user}!
/automessage action:list
/automessage action:remove channel:#general phrase:hello
/anonymous message:Hola, comunidad
/confess message:Quiero compartir algo de forma anónima
```

Run setup in the Matator server and select the Matator text channel that should receive Discord messages. Then configure the Discord side with `/bridge setup`, select the Discord text channel that should receive Matator messages, and supply the Matator invite link and server ID. Both selected channels and both server IDs must match before messages flow. Each user has a five-second cooldown.

## 1. Before using commands

Matator commands are Matador application commands and start with `/`. They are not Discord prefix commands. Type the command name exactly as shown in the Matador command picker, then choose the options in the interface.

**Important:** command names such as `/role-create` and `/role-assign` are fixed identifiers. The Spanish translations below are explanations only. Typing `/crear-rol` will not call `/role-create`.

## 2. Command list and Spanish meanings

The following 58 commands are registered in Matator's own registry. Action values are English identifiers following the Discord style; descriptions, validation messages and replies remain Spanish. This list does not import or synchronize the Discord command registry.

| Exact Matator command | Meaning in Spanish | Actions or scope |
| --- | --- | --- |
| `/dashboard` | Panel de administración | Abre el panel privado del servidor. |
| `/help` | Ayuda | Muestra todos los comandos registrados. |
| `/ping` | Comprobar respuesta | Confirma que Bixie responde. |
| `/about` | Información de la instancia | Explica que Matator y Discord tienen runtimes y datos independientes. |
| `/status` | Estado del proceso | Muestra estado y tiempo activo. |
| `/server` | Resumen del servidor | Canales, roles y miembros en caché. |
| `/placeholders` | Variables de mensajes | Lista variables comunitarias compatibles. |
| `/community-setup` | Configurar comunidad | Bienvenida, despedida, CAPTCHA, canales para mensajes anónimos y confesiones, sugerencias, presentaciones y actividades. |
| `/community-test` | Probar comunidad | `welcome`, `goodbye`, `verification`, `suggestions`, `introductions`, `reaction-roles`, `counters`, `embed`. |
| `/community` | Probar comunidad como Discord | `action:test` y una función opcional. |
| `/verification` | Administrar CAPTCHA | `setup`, `status`, `panel`, `disable`; usa los mismos paneles y pruebas que Community Setup. |
| `/giveaway` | Sorteos gratuitos | `start`, `end`, `list`; una participación gratuita por persona, hasta 10 ganadores y cierre automático. Sin pagos ni apuestas. |
| `/automessage` | Respuestas automáticas | `add`, `edit`, `remove`, `list`; reglas por canal y frase, con variables `{user}`, `{server}`, `{role}` y 30 s de espera por miembro/regla. |
| `/anonymous` | Mensaje anónimo | Publica texto sin adjuntar el ID del remitente a la tarjeta o a la configuración persistente. | 
| `/confess` | Confesión anónima | Igual que `/anonymous`, con canal y pausa separados. |
| `/suggest` | Sugerencia | Formulario privado y tarjeta con votos. |
| `/introduce` | Presentación | Publica presentación con formulario privado. |
| `/birthday` | Cumpleaños | `set`, `remove`, `status`, `set-channel`, `clear-channel`, `set-timezone`. |
| `/security` | Centro de seguridad | Consulta filtros y estado general. |
| `/security-config` | Configurar filtros | `spam-on/off`, `links-on/off`, `invites-on/off`, `caps-on/off`, `mentions-on/off`, `blocked-on/off`, `honeypot-set/clear`, `log-set/clear`, `blocked-add/remove`, `allow-domain-add/remove`, `exempt-channel-add/remove`, `exempt-role-add/remove`. |
| `/security-toggle` | Activar o pausar seguridad | `enable`, `disable`. |
| `/mod` | Moderación | `warn`, `warnings`, `clear-warnings`, `timeout`, `untimeout`, `kick`, `ban`, `unban`, `purge`, `reports`, `resolve-report`. |
| `/report` | Reportar | Envía reporte privado a moderación. |
| `/autoreact` | Reacciones automáticas | `add`, `remove`, `list`. |
| `/experience` | Experiencia | `status`, `enable`, `disable`, `set-channel`, `clear-channel`. |
| `/rankup` | Sistema de niveles | `enable`, `disable`, `status`. |
| `/rank` | Rango | Consulta rango propio o de un miembro. |
| `/leaderboard` | Clasificación | Top de experiencia del servidor. |
| `/profile` | Perfil | Perfil básico local, roles visibles y XP. |
| `/ticket` | Tickets | `open`, `close`, `status`; panel público desde dashboard. |
| `/economy` | Economía local | `balance`, `work`, `daily`, `inventory`, `shop`, `buy`, `history`, `grant`. |
| `/counter` | Contadores | `create`, `edit`, `list`, `delete`, `refresh`. |
| `/counter-setup` | Asistente de contadores | Sin opciones abre asistente; `channel` + `kind` configuran un canal existente. |
| `/counter-remove` | Retirar contador | Restaura nombre anterior y conserva el canal. |
| `/role-create` | Crear rol | Crea rol con permisos cero por defecto. |
| `/role-rename` | Renombrar rol | Cambia nombre de rol existente. |
| `/role-delete` | Eliminar rol | Requiere `confirm:true`. |
| `/role-assign` | Asignar rol | Asigna rol a un miembro. |
| `/role-remove` | Retirar rol | Retira rol a un miembro sin borrar el rol. |
| `/roles` | Listar roles | Lista roles visibles del servidor. |
| `/role-setup` | Panel de roles por reacción | Tarjeta con reacciones Unicode que asignan y retiran roles. |
| `/interactionrole` | Alias de Discord | Abre el mismo panel que `/role-setup`. |
| `/voice-rooms` | Salas de voz temporales | `setup`, `status`, `disable`, `invite`, `remove-member`, `delete`; panel público, salas públicas/privadas y eliminación por inactividad. |
| `/autorole-add` | Añadir autorol | Asigna rol a futuros miembros. |
| `/autorole-remove` | Quitar autorol | Detiene futuras asignaciones automáticas. |
| `/autorole-list` | Listar autoroles | Muestra los roles automáticos. |
| `/role-schedule` | Programar rol | `add`, `remove`, `list`, `cancel`. |
| `/channel-permissions` | Permisos de canal | `list`, `status`, `set`, `private`, `allow-role`, `remove-role`, `public`, `sync-category`, `unsync-category`. |
| `/channel-template` | Plantillas de canales | `list`, `apply`. |
| `/role-template` | Plantillas de roles | `list`, `apply`. |
| `/embed` | Editor de tarjetas | Editor nativo Matator con vista previa privada. |
| `/emoji` | Emojis | Lista, añade o elimina según disponibilidad de la API. |
| `/upload-file` | Subir archivos | Recibe adjuntos por DM y los publica en un canal. |
| `/invite` | Invitación del servidor | Crea invitación Matator; no genera OAuth para invitar al bot. |
| `/invites` | Listar invitaciones | Muestra invitaciones de ese servidor Matator. |
| `/import` | Importar estructura | Importa roles, canales y categorías desde Discord. |
| `/bridge` | Bixie Relay | `setup`, `status`, `disconnect`; relay de texto entre plataformas. |
| `/babel` | Torre de Babel global | Sin opciones abre la web; `message`, `shape` y `color` aportan un bloque a la torre compartida mediante Bixie Relay. |

**Babel Tower:** `/babel` abre la página compartida sin configuración. Para aportar un bloque desde Matator, el servidor debe tener `/bridge` configurado también en Discord; la API local autentica la solicitud, valida el par y transforma el ID Matator en un identificador seudónimo estable. La torre web mantiene el cooldown global de una hora para ese seudónimo. Cada cuenta Matator y Discord conserva su identidad independiente.\n\nLa lista refleja el registro actual (`src/bixie_matator/commands/registry.py`). Las funciones que aparecen en el catálogo Discord y no están aquí siguen pendientes o requieren APIs que Matator no ofrece.

Los canales de `/anonymous` y `/confess` se configuran desde `/community-setup`. La pausa por miembro es temporal y vive en memoria; se reinicia cuando el proceso Matator se reinicia. Las tarjetas públicas no muestran ni guardan el ID del remitente junto al texto, aunque Matator sigue procesando la interacción que recibe.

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

Community settings belong to the current Matator server and are stored separately from Discord under \`$MATATOR_HOME/.state/community.json\`. Instead of adding a command for each setting, Bixie provides one private setup panel.

### Open Community Setup

Run:

~~~text
/community-setup
~~~

Choose one of the sections in the private menu: **Welcome messages**, **Farewell messages**, **CAPTCHA verification**, **Suggestions**, **Introductions**, or **Community activities**. Follow the buttons, channel/role menus and short forms. Your setup session belongs to the member and server that opened it.

You need Matador **Admin** or **Manage server** to change community settings. Ordinary members do not need access to the setup panel to use the configured submission commands.

### Welcome and farewell

Open **Community Setup → Welcome messages**, choose \`#welcome\`, and enter:

~~~text
Welcome {user} to {server}!
~~~

Welcome placeholders are \`{user}\`, \`{user_id}\` and \`{server}\`.

Open **Farewell messages**, choose \`#farewell\`, and enter:

~~~text
{user_id} has left {server}.
~~~

Matador's member-leave event reliably provides the user ID, not a full member profile. That is why \`{user_id}\` is the safe departure placeholder.

### Rules and CAPTCHA verification

Open **Community Setup → CAPTCHA verification → Create CAPTCHA panel**. Select the channel for the rules card, the safe role to grant after success, and one of the challenge methods. Then enter a panel name, card title, rules text, expiry and maximum attempts.

Bixie adapts three of the verification styles used by its Discord bot:

| Method in the setup menu | What happens |
| --- | --- |
| **Private six-digit code** | Bixie opens a direct message, sends a one-use code and waits for the member's reply in that DM. |
| **Private maths challenge** | Bixie sends a small maths question by DM. The member replies with the answer. |
| **Word sequence · buttons** | A word appears briefly in a private interaction. After it is hidden, the member reconstructs it with letter buttons in the correct order. |

Each panel supports an expiry of 60–1,800 seconds and 1–10 attempts. Wrong answers use up attempts. Exhausting them starts a 60-second cooldown. An expired challenge or a disabled panel cannot grant the verified role. Up to 20 active panels can be configured independently in the same server, each with its own channel, role and challenge method.

The reward role must not have Admin, Manage server or Manage roles permissions. Bixie also checks that the panel is still active and that the role is still safe when the challenge finishes.

**Important access-control note:** passing the CAPTCHA assigns the verified role; it does not set channel visibility. Configure Matador's channel permissions separately so only verified members can see the intended member channels. Check those rules before inviting members. For code and maths challenges, members must be able to receive DMs from the bot and Matator must deliver the corresponding private-message `MESSAGE_CREATE` events. The word-sequence challenge uses private buttons instead.

The current Matator version does not copy Bixie's website-only wait, Cloudflare Turnstile or website challenge modes. It uses methods that can run natively through Matator's bot SDK.

Older rules-only panels created by the previous release are recognised and now start the word-sequence CAPTCHA. You can disable or replace them from the CAPTCHA verification section.

### Suggestions

After an administrator selects **Community Setup → Suggestions** and chooses \`#suggestions\`, members can run:

~~~text
/suggest
~~~

The suggestion form is private. Bixie posts a card in the configured channel with 👍 and 👎 voting buttons. A member can change their vote or press the same choice again to remove it. Moderators with Admin or Manage server can use the card's **Accept** or **Decline** controls. Closed suggestions lose their voting controls.

### Introductions

After an administrator selects **Community Setup → Introductions** and chooses \`#introductions\`, members can run:

~~~text
/introduce
~~~

The member completes a private form; Bixie publishes the introduction as a card in the selected channel.

### Polls, events and announcements

Open **Community Setup → Community activities**.

For a poll, choose a channel, question, 2–10 unique choices separated by \`|\`, and a duration between 1 and 168 hours. Matator publishes its native poll.

For a planned event, enter the event name, location, and start/end date-times using ISO 8601 with a UTC offset. For example: \`2030-01-03T18:00:00-05:00\`. The start must be in the future and the end must be later.

For an announcement, choose a channel and enter a title and message. Bixie posts a Matator card.

### Community Test

Use a feature option to make Bixie exercise that feature. For example, this sends the welcome message you configured to your own Matator direct messages:

~~~text
/community-test feature:welcome
~~~

Bixie renders the saved template with your name, user ID and the current server name. It does not post a fake join message in `#welcome` and does not notify the whole server.

Other available tests:

~~~text
/community-test feature:goodbye
/community-test feature:verification
/community-test feature:suggestions
/community-test feature:introductions
/community-test feature:reaction-roles
/community-test feature:counters
/community-test feature:embed
~~~

**What each test does:**

- **Farewell:** sends your configured departure template to your own direct messages. The `{user}` placeholder follows the real Matator leave event and uses your user ID.
- **Verification:** opens the configured CAPTCHA method (private code, maths or word-sequence buttons). Completing it confirms the challenge works but never assigns a role.
- **Suggestions / introductions:** briefly publishes a clearly marked `[BIXIE TEST]` card in the configured destination, then deletes it. It does not save a suggestion or an introduction. If Matator refuses deletion, the bot tells you which test card remains.
- **Reaction roles:** adds and removes Bixie's own reaction on the first configured panel. It checks that the reaction endpoint works without assigning or removing any member role.
- **Counters:** executes the live counter refresh, then restores the channel names to what they were before the test. The response reports any name it could not restore.
- **Embed:** builds a real Matator card and sends it privately to you instead of posting it in a public channel.

To inspect the whole setup without exercising a feature, run:

~~~text
/community-test
~~~

This runs the read-only diagnostic: it checks saved channels, CAPTCHA roles and panel messages, reaction-role mappings, counters, Gateway/cache availability, registered handlers and the embed-card builder. A diagnostic PASS does not prove that every member can receive DMs or that all live permissions and role hierarchy settings are correct.

Community Setup and Community Test require Matador Admin or Manage server.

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

Run the wizard:

```text
/counter-setup
```

Choose what to count (**members**, **channels** or **roles**), then choose **Use existing channel** or **Create new counter channel**. The create option asks for a channel name and creates a Matator text channel. You can also configure an existing channel directly:

```text
/counter-setup channel:#member-counter kind:members
/counter-setup channel:#channel-counter kind:channels
/counter-setup channel:#role-counter kind:roles
```

The selected or newly created channel is renamed to a count label, for example `👥 Members: 123`, `💬 Channels: 18` or `🎭 Roles: 12`. Bixie updates the name when the corresponding Matator Gateway event changes the cached count. Removing a counter restores the channel's original name; it does not delete the channel.

To stop a counter and restore the channel's previous name:

```text
/counter-remove channel:#member-counter
```

**Important member-count setting:** open the Matador developer portal, enable **Server members** for the bot, and restart Bixie Matator before setting up a member counter. Without that setting Matator only sends the bot in its member list, so Bixie refuses to create a misleading count. Channel and role counters do not require this setting.

Reaction-role and autorole commands require Matador Admin or Manage roles. Counter commands require Matador Admin or Manage server, because they rename channels. The bot itself must have permission and role hierarchy to make the requested change. The setup wizard can create a new text channel for a counter. Removing a counter restores its original name and never deletes the channel.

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

For the full upstream SDK/API links and the dependency compatibility note, see the [external reference guide](/matador?doc=reference).