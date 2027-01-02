# Matator command reference

Bixie Matator is an independent, unofficial community implementation. It is not made, published, approved, endorsed, operated or supported by Matador or its team. It is not a built-in platform feature or an official integration. If a server member says that it is official, that statement is incorrect; a member cannot confer official status or establish an affiliation.

This document describes commands currently registered in this repository; it is not a catalogue of every feature available on the Matador platform.

For copyable command examples, form walkthroughs, Spanish explanations and troubleshooting, see [EXAMPLES.md](EXAMPLES.md). Slash-command identifiers remain in English; text commands also accept the `b;` and `b!` prefixes and the documented Spanish aliases.


## Web dashboard

The OAuth dashboard, explicit server picker, searchable server list and 25 administrative sections are documented in [DASHBOARD.md](DASHBOARD.md). The dashboard has its own Matator session and server permissions; it does not share Bixie Discord sessions or server IDs.

## Interaction behaviour and troubleshooting

Matator sends chat commands and component actions through the Gateway `INTERACTION` event. Bixie uses native Matator handlers for commands, menus and other components; a Discord-style payload or event is not interchangeable. The SDK requires the first acknowledgement within five seconds. Slow operations must call `interaction.wait(...)` first, then complete with `interaction.edit(...)` within fifteen minutes. For menus/buttons that update the original card, defer with `update=True` and finish with `edit`; do not call `reply` or `update` again after deferring. The PATCH response only supports content, cards, buttons and menus. Forms require every field to be filled in.

Read [MATATOR_INTERACTIONS.md](MATATOR_INTERACTIONS.md) for the current `matador-chat` 0.5.x contract, form and menu examples, command-replacement behaviour, Gateway settings and diagnostic log messages. Enable **Message content** in the Matator developer portal for Bixie's guided chat-input questions, and **Server members** for complete member caches, role checks and member counters. A registered command alone does not prove that its handler can perform the requested API operation.

## External platform and SDK references

- [Python package on PyPI](https://pypi.org/project/matador-chat/)
- [Python library documentation](https://matador.bjarnos.dev/)
- [Python library source](https://bixiehub.go.altare.global/docs/?doc=matador-sdk)
- [REST API documentation](https://matador.bjarnos.dev/api/)
- [REST API OpenAPI specification](https://matador.bjarnos.dev/api/openapi.json)
- [Matador-hosted Python integration page](http://matador.chat/i/python)
- [Expanded SDK/API and compatibility guide](https://bixiehub.go.altare.global/docs/?doc=matador-api)

The SDK and API references are maintained outside Bixie. Use the API documentation and OpenAPI schema for route details; do not infer HTTP routes or payload fields from SDK helper names. A platform-hosted Python integration listing does not indicate that this bot or its library is official.

## Quick command examples

```text
/dashboard
/tools
/social
/voice action:join channel:#voice
/voice action:status
/voice action:leave
/help
/ping
/status
/diagnostics
/server
/placeholders
/community-setup
/verification action:setup
/verification action:status
/verification action:panel panel_id:abc123
/verification action:disable panel_id:abc123
/community action:test feature:welcome
/community-test feature:goodbye
/suggest
/introduce
/birthday action:set date:05-21
/birthday action:status
/birthday action:set-channel channel:#birthdays
/birthday action:set-timezone timezone:America/Bogota
/birthday action:remove
/security
/security-config action:spam-on
/security-config action:honeypot-set channel:#honeypot
/security-toggle action:enable
/mod action:warnings member:@ExampleMember
/mod action:warn member:@ExampleMember reason:Please review this behaviour
/mod action:cases
/mod action:case value:1
/purge amount:25
/purgeall amount:250 confirm:true
/report reason:Please review this behaviour

# Matator text commands
b;help
b!ping
b;diagnostico
b;purge 25
b;purge 25 @ExampleMember
b;purgeall 250 confirmar
b;mod cases
b;mod case 1
b;experience add-reward --nivel 5 --rol @Veteran
b;experience list-rewards
b;experience remove-reward --nivel 5
/autoreact action:add channel:#general emoji:🌸 keyword:hello
/autoreact action:list
/experience action:status
/experience action:set-channel announcement_channel:#level-ups
/rankup action:enable
/rank user:@ExampleMember
/leaderboard limit:10
/profile user:@ExampleMember
/ticket action:open reason:I need support
/ticket action:status
/counter action:create kind:members label:Members channel_type:text
/counter action:list
/counter action:refresh
/counter action:edit channel:#member-counter label:Community
/counter action:delete channel:#member-counter
/counter-setup
/counter-setup channel:#member-counter kind:members
/counter-remove channel:#member-counter
/roles
/role-create name:Community Helper
/role-rename role:Community Helper name:Community Support
/role-assign person:@ExampleMember role:Community Support
/role-remove person:@ExampleMember role:Community Support
/role-delete role:Old Event Role confirm:true
/role-setup
/interactionrole
/autorole-add role:New Member
/autorole-remove role:New Member
/autorole-list
/role-schedule action:add member:@ExampleMember role:Community Helper minutes:60
/role-schedule action:list
/role-schedule action:cancel schedule_id:abc123
/channel-permissions action:list channel:#general
/channel-permissions action:set channel:#general permission:send_messages mode:deny
/channel-template action:list
/role-template action:list
/embed
/emoji action:list
/upload-file channel:#general
/invite
/invites
/import
/bridge action:setup discord_invite:https://discord.gg/example discord_server_id:123456789012345678
/bridge action:status
/bridge action:disconnect
/voice-rooms action:setup
/voice-rooms action:status
/voice-rooms action:invite channel:#sala-privada member:@ExampleMember
/voice-rooms action:remove-member channel:#sala-privada member:@ExampleMember
/voice-rooms action:delete channel:#sala-privada
/voice-rooms action:disable
/babel
/babel message:Hello Babel shape:heart color:#8B5CF6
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

Action values use Discord-style identifiers (English), while command descriptions and replies remain in Spanish. The complete command inventory and platform parity map are in [DISCORD_MATATOR_MIGRATION.md](DISCORD_MATATOR_MIGRATION.md). Select members and roles using Matator's native pickers; `/embed` uses private forms and preview controls, and `/ticket` can publish its public panel through the dashboard.

## Voice connection

Use `/voice action:join channel:#voice` to connect Bixie to a selected voice channel in the current Matator server. `/voice action:status` reports the active call, and `/voice action:leave` disconnects. The `voice` extra is optional and must be installed manually in a separate maintenance step (`pip install -e ".[voice]"`). Bixie's automatic Matator startup deliberately installs only the core package, so missing WebRTC dependencies cannot block the bot; `/voice` reports that the feature is unavailable until the extra is installed. Matator currently permits one call per bot; connecting to another channel replaces the earlier call. The SDK can play audio but cannot hear other participants, so this command is not a voice listener, transcriber or TTS service.

This is separate from `/voice-rooms`, which creates temporary public/private voice channels and publishes a room-creation panel.

## Global Bixie profile banner

When Matator starts, Bixie reuses the existing animated `profileBanner` image attachment already stored in the Discord image channel. The Discord process refreshes that attachment's signed CDN URL and passes only the image URL to the isolated Matator child process. Matator downloads the GIF with a size and host check, uploads it through its native media endpoint, then applies the returned media name with `bot.account.edit_me(banner=...)` (`PATCH /me`). It does not create a new command, copy Discord IDs into Matator state, or reuse Discord storage.

This is a global Matator bot-profile setting, not a server banner. The API exposes a `banner` field for the bot's own profile; the SDK method accepts additional keyword fields even though its short docstring omits that field. If the upload or profile update is rejected, the existing Matator banner is left unchanged and the failure is logged.

## Rotating profile status

Bixie rotates its custom Matator profile status after the Gateway sends `READY`. It uses the native `bot.account.edit_me(status=...)` operation and moves to the next of 11 messages every 30 seconds by default. The messages mirror the expanded Bixie Discord rotation. Matator supports one custom status string, not Discord's separate Playing, Watching, Listening or Streaming activity types.

Default messages include:

- `{servers} servidores · {members} miembros`
- `Explorando el océano de Bixie 🌊`
- `Las ideas de la comunidad · /help`
- `Las nuevas aventuras de la comunidad`
- `Compitiendo por una comunidad más bonita`
- `🌊 Nadando entre {members} personitas`
- `Creando nuevas aventuras`
- `Escuchando a quienes hacen crecer Bixie`
- `💜 Siempre cerca de tu comunidad`
- `Bixie está activa hace {uptime} min`
- `Acompañando a la comunidad en directo`

Configure the rotation in Altare's environment:

~~~env
MATATOR_ROTATING_STATUSES=Welcome to Bixie | try /help | keeping your community cosy
MATATOR_STATUS_INTERVAL=30
~~~

Separate custom messages with `|`. The interval is clamped to 15–3,600 seconds. Leave the statuses variable blank to use the defaults, or set it to `off` to disable rotation. Status text is limited to 100 characters per message. `{servers}` and `{members}` use Matator's own Gateway cache; when any server member list is incomplete, the member placeholder reads `sin datos`. `{uptime}` is the Matator process uptime in minutes.

This changes the bot's custom profile status text. It does not toggle the online/idle presence. The rotation starts once the Matator Gateway is ready and avoids launching a second rotation loop after a Gateway reconnect.
## Command catalogue

| Command | Purpose | Access and safeguards |
| --- | --- | --- |
| `/ping` | Check whether the bot responds. | Private reply. |
| `/about` | Describe this Matator instance. | Confirms that its runtime, commands and data are separate from the Discord bot. |
| `/help` | List the registered commands. | Updated with the central command registry. |
| `/status` | Show whether the process is online and its uptime. | Does not expose host details or internal process information. |
| `/diagnostics` | Generate a private, read-only support report for the Matator runtime. | Shows Python/SDK versions, Gateway cache counts, current-server cache completeness and storage availability; never includes tokens, identifiers, member names or message content. |
| `/server` | Show a read-only summary of the current Matator server's cached channels, roles and members. | Requires a verified server context; member count is labelled unavailable if the Server members cache is disabled. |
| `/placeholders` | List the three variables supported in community welcome/farewell templates. | Private reply; does not claim support for Discord-only variables. |
| `/upload-file` | Privately receive up to three attachments and forward them to a selected Matator text channel. | Requires Admin or Attach files. Files arrive in a DM, are size-limited to 8 MiB each / 16 MiB total, and executable extensions are rejected. The destination must be a text/announcement channel in the same server. |
| `/emoji` | List cached emojis, add a new PNG/JPEG/WebP/GIF image, or delete a cached emoji by name. | Add/delete require Admin or Manage server. Image upload happens in DM and is limited to 5 MiB. Matador applies emoji changes through SERVER_UPDATE; its add endpoint does not return the new emoji ID. |
| `/invite` | Create an invite using Matador's native invite API. | Requires Admin or Create invites. Displays a URL only when the API returns one; otherwise it displays the returned code without guessing a URL. |
| `/invites` | List the invite records returned by Matador for this server. | Requires Admin or Create invites. Private reply; URLs and codes are displayed only when present in the API response. |
| `/profile` | Show a member's Matator server profile, cached roles and Bixie XP level. | Requires the selected member to be present in the Gateway member cache; uses a private response. It does not provide social customization or follower features. |
| `/dashboard` | Open the private, interactive Matator control panel. | Menu sessions are bound to the user and server and expire after 15 minutes. Pending systems are labelled honestly and cannot be activated from placeholder controls. |
| `/tools` | Open the native tools panel directly. | Routes to the working Matator card, emoji, file-upload and counter handlers; it does not duplicate their implementation. |
| `/social` | Open the Matator social/profile hub. | Provides the available private profile lookup; customization, followers and other social modules remain explicitly marked as pending. |
| `/voice` | Connect Bixie to a selected voice channel, inspect the active call or disconnect. | Requires the optional WebRTC extra, installed manually; it is intentionally excluded from Bixie's automatic startup install. One call per bot; the SDK cannot hear other participants, so this does not provide listening, transcription or TTS. The selected channel must be a voice channel in the current server. |
| `/security` | Inspect this server's native security settings. | Requires Matator Admin or Manage server. |
| `/security-config` | Enable or configure anti-spam, links, invites, caps, mentions, blocked words, Honeypot and exemptions. | Requires Matator Admin or Manage server; channel and role selections are validated against this server's cache. |
| `/mod` | Manage warnings, timeouts, kick/ban, reports and bounded message cleanup. | Checks the Matator permission needed for each action. Kick, ban, clear-warnings and purge require `confirm:true`; purge is limited to 50 messages. |
| `/purge` | Delete up to 50 recent messages in the current text channel. | Requires Manage messages. Supports an optional target member and stores a moderation case. |
| `/purgeall` | Delete up to 1,000 accessible messages from the current channel. | Requires Manage messages and explicit `confirm:true`; stores a moderation case. |
| `/mod action:cases`, `/mod action:case value:1` | Review the latest moderation cases or inspect one case by number. | Per-server records in `$MATATOR_HOME/.state/security.json`; requires Manage server. Text forms are `b;mod cases` and `b;mod case 1`. |
| `/report` | Save a private report for moderator review. | Reports are scoped to the current Matator server and are not published in public chat. |
| `/autoreact` | Add, list or remove automatic reactions in a text channel. | Requires Matator Admin or Manage server. Rules are stored per server, support optional keyword matching and add at most three configured reactions to one message. |
| `/embed` | Open the compact embed-card wizard. | Uses short private steps and a preview; nothing is published until the user selects Publish card. |
| \`/community-setup\` | Open the private, section-based community setup panel. | Requires Matador Admin or Manage server. It configures welcome/farewell messages, CAPTCHA verification, suggestions, introductions, polls, events and announcements through menus and short forms. |
| \`/community-test\` | Exercise one configured community feature, or run the full diagnostic when no feature is selected. | Requires Matador Admin or Manage server. Feature tests send welcome/farewell previews and embed cards privately, run test-only CAPTCHA challenges, publish and delete temporary suggestion/introduction cards, test the reaction API without changing member roles, and refresh then restore counter channel names. |
| \`/suggest\` | Submit a community suggestion through a private form. | Requires a configured suggestions channel. The published card supports member votes and moderator accept/decline actions. |
| \`/introduce\` | Publish a member introduction through a private form. | Requires a configured introductions channel. |
| `/role-create` | Create a role. | Defaults to zero permissions; optional permissions must pass the safe allow-list. |
| `/role-rename` | Rename a selected role. | Requires Matador Admin or Manage roles. |
| `/role-delete` | Delete a selected role. | Requires Matador Admin or Manage roles and `confirm=true`. |
| `/role-assign` | Assign a role to a selected member. | Requires Matador Admin or Manage roles. |
| `/role-remove` | Remove a role from a selected member. | Requires Matador Admin or Manage roles. |
| `/roles` | List cached server roles in position order. | Private reply; omits the default role, raw role IDs and permission masks. |
| `/role-setup` | Create a message-based emoji reaction-role panel. | Requires Matator Admin or Manage roles. Supports up to 15 Unicode emoji mappings. Automated roles with Admin, Manage server or Manage roles are excluded. |
| `/interactionrole` | Discord-style alias for `/role-setup`. | Opens the same Matator-native reaction-role builder. |
| `/role-schedule` | Schedule a one-time role addition/removal, list pending/failed schedules or cancel a pending item. | Requires Matador Admin or Manage roles. Only cached members and existing non-privileged roles are accepted. Delays are 1–10,080 minutes; operations revalidate before execution and retry transient failures up to three times. |
| `/channel-permissions` | Inspect and change channel-level allow/deny rules, make a channel private with an explicit role allow list, restore its previous visibility, or sync a child channel with its category. | Requires Admin or Manage channels. Rules are separate from server role permissions. Supported switches: view channel, send messages, read history, attach files, add reactions, mention everyone, manage messages, manage channel and create invites. |
| `/channel-template` | List or apply a public channel preset (`minimal`, `community`, `gaming`, `support-public`). | Applying requires Admin or Manage channels. Existing names are skipped; channels use Matador's default permissions. It does not create private channels or overwrite permissions. |
| `/role-template` | List or apply a role preset (`minimal`, `community`, `creator`). | Applying requires Admin or Manage roles. Existing names are skipped; only ordinary channel/message/attachment/reaction permissions are granted, never Admin, Manage server, Manage roles or moderation. |
| `/autorole-add` | Add a role to the automatic join-role list. | Applies only to future members. Requires Matador Admin or Manage roles. Privileged roles are excluded. |
| `/autorole-remove` | Remove a role from the automatic join-role list. | Existing members keep the role; only future assignments stop. |
| `/autorole-list` | List automatic join roles. | Private response. |
| `/counter` | Create, edit, list, delete or refresh live counters. | Requires Matator Admin or Manage server. Actions: `create`, `edit`, `list`, `delete`, `refresh`. `create` creates a text, voice or forum channel automatically. Values: `members`, `people`, `bots`, `channels`, `roles` or members of a selected role. Member-derived values need a complete Gateway member cache. `delete` restores the original name and keeps the channel. |
| `/counter-setup` | Guided counter creation or configuration of an existing channel. | Requires Matator Admin or Manage server. The wizard asks for a label and creates a new text channel; use both `channel` and `kind` to link an existing channel. |
| `/counter-remove` | Stop a channel counter and restore its previous name. | Requires Matator Admin or Manage server. Only removes the counter configuration for the selected channel. |
| `/import` | Import Discord channels, categories and roles. | Caller needs Matator Admin; Bixie must be in the source Discord server with Administrator. Channel-specific permission overwrites are not copied. A private preview requires confirmation. |
| `/bridge` | Connect this Matator channel to a Discord channel. | Requires Matator Admin or Manage server. Actions: `setup`, `status`, `disconnect`. Both platform sides must match before text messages relay; includes a five-second per-user cooldown. |
| `/babel` | View the shared Bixie Babel Tower or submit a block from Matator. | The view command works directly; contributions require an active Discord–Matator Relay pair and are saved to the same global web tower. Uses a stable pseudonymous ID for the Matator account and the global one-hour cooldown. |
| `/voice-rooms` | Publish a panel for members to create temporary public/private voice rooms. | Actions: `setup`, `status`, `disable`, `invite`, `remove-member`, `delete`. Private rooms allow their owner and up to 25 invited members. The SDK cannot set a category parent or force-move a member into the new call; members join manually. Empty-room cleanup is best-effort during this process. |
| `/ticket` | Open, close or check a private ticket. | Actions: `open`, `close`, `status`. The public panel is configured from `/dashboard` → Tickets. |
| `/community` | Discord-style `test` entry point for community feature tests. | `action:test`; delegates to the same native test handler as `/community-test`. |
| `/verification` | Open the CAPTCHA administration panel, list active panels, inspect one panel or disable one/all panels. | Actions: `setup`, `status`, `panel`, `disable`. Reuses the native CAPTCHA builder and panel records from Community Setup. |
| `/giveaway` | Create, list or end a free community giveaway. | Actions: `start`, `list`, `end`. One free entry per member, 1–10 winners, 1–10,080 minutes, no paid entries, stakes or betting. |
| `/automessage` | Configure automatic text replies for selected channels and phrases. | Actions: `add`, `edit`, `remove`, `list`. Supports `{user}`, `{server}`, `{role}`; per-user/per-rule 30-second cooldown; mentions are rendered as plain text. |
| `/anonymous` | Publish a text-only anonymous message to the configured channel. | The public card and persistent community configuration do not include the sender ID. Member cooldown (default 30 seconds) is held in process memory only. |
| `/confess` | Publish a text-only anonymous confession to the configured channel. | Separate channel and cooldown (default 120 seconds); no sender ID is attached to the public card or stored with the text. |
| `/economy` | Use the server-local economy. | Actions: `balance`, `work`, `daily`, `inventory`, `shop`, `buy`, `history`, `grant`; this is a limited Matator implementation, not full global Discord economy parity. |

The catalogue is assembled only by `commands/registry.py`. The experience module registers `/experience`, `/rankup`, `/rank` and `/leaderboard`. Each feature module exposes one registration function, and the registry includes only modules with working handlers and tests. Do not register a feature a second time from `app.py`.

**Important:** slash command names and action values are the exact identifiers Matator registers. Actions use Discord-style English values; descriptions and responses are Spanish. The command registries and storage for Discord and Matator remain independent.

## Bixie Relay

Run `/bridge action:setup` in the Matator server. Use the `matator_channel` channel picker to select the Matator text channel that should receive Discord messages, then provide the HTTPS Discord invite link and matching Discord server ID. The Discord bot must already be in that server. In Discord, run `/bridge setup`, select the destination Discord text channel with the `discord_channel` picker, and provide the Matator invite and Matator server ID. Neither side assumes that the command's current channel is the destination. The bridge activates only after both selected channels and both server IDs match.

Use `/bridge action:status` on Matator or `/bridge status` on Discord to inspect the connection. Use `/bridge action:disconnect` on Matator or `/bridge disconnect` on Discord to remove that platform's configuration. Text messages are relayed with the source platform and username. Each user has a five-second cooldown. Bot messages are ignored to prevent loops; mentions are neutralised. Attachments, embeds, reactions, edits and threads are not included in this first version.

Matator's endpoint settings are stored under `$MATATOR_HOME/.state/bridge.json`, separate from Discord storage. The Node/Python transport uses a random bearer token on a localhost-only HTTP server; the Discord bot token is not sent to Matator.

## Embed-card editor

Run `/embed` in the channel where the card should appear. Instead of one tall form, the editor asks for one small item at a time:

1. Enter the title.
2. Enter the description in its own text box.
3. Review the preview. Use the buttons to edit the title or description, choose a colour, add or edit one field, publish, or cancel.

The title is required and may contain 1–256 characters. The description is optional and may contain up to 4,000 characters. The colour defaults to `#8b5cf6`; a custom value must be a six-digit hexadecimal colour. A field name may contain up to 256 characters and its value up to 1,000 characters. Add a description or a complete field before publishing.

Each form is private and contains only one short input (the field editor separates its name and value too). The preview is private and bound to the person and channel that started the draft. Drafts expire after 15 minutes and are discarded when the process restarts. Nothing is published until **Publish card** is selected.

The publisher uses Matador's documented `cards` payload with `title`, `text`, `color` and `fields`. It does not use Discord embed builders or Discord message payloads.

## Experience and levels

The level system is opt-in per Matator server. It stores its own state in `$MATATOR_HOME/.state/experience.json`; it does not read Discord XP or member records.

~~~text
/rankup action:enable
/experience action:status
/experience action:set-channel announcement_channel:#level-ups
/experience action:add-reward level:5 role:@Veteran
/experience action:list-rewards
/experience action:remove-reward level:5
/rank
/rank user:@ExampleMember
/leaderboard limit:10
/profile
/profile user:@ExampleMember
/experience action:clear-channel
/rankup action:disable

# Matator text commands; named options accept Spanish aliases
b;experience add-reward --nivel 5 --rol @Veteran
b;experience list-rewards
b;experience remove-reward --nivel 5
~~~

Members earn 15–25 XP from eligible messages, with a 60-second per-member cooldown. Bot messages, direct messages and very short messages are ignored. Levels use a quadratic threshold (100 × level² XP). Level-up announcements are optional and are sent only to the selected channel. The system must be enabled with `/rankup action:enable`; a newly installed module does not start awarding XP automatically. Enable Matador's **Message content** bot setting and restart the Matator process so the Gateway delivers message text.

Level rewards are configured with `/experience action:add-reward level:5 role:@Veteran`. Use `list-rewards` to inspect the rules or `remove-reward` to stop future grants. The level must be between 1 and 100, and the selected role must exist in the current Matator server cache. `@everyone` and roles carrying Administrator, Manage server or Manage roles are rejected. Reward changes require the caller to have Matator Administrator or Manage roles. The bot itself must also have permission and a role hierarchy that permits the assignment; Matator's API remains authoritative.

A role is assigned when a member reaches its configured level. Members who had already reached that level when the rule was created are marked as already passed and do not receive it retroactively. Successful assignments are recorded per member and server. A failed assignment is retried after a later XP-awarding message; removing a reward rule does not remove roles already assigned to members.

## Community system

Community settings and records are stored separately from Discord under \`$MATATOR_HOME/.state/community.json\`, grouped by Matator server ID. The setup experience is deliberately centralised: administrators run one command, then configure each feature from a private panel. It does not create a separate slash command for every setting.

### Open Community Setup

~~~text
/community-setup
~~~

The private panel contains six sections: welcome messages, farewell messages, CAPTCHA verification, suggestions, introductions, and community activities. Select a section, choose channels or roles from Matator's native menus, and complete the short forms. Buttons return to the dashboard, disable a feature or manage an existing verification panel.

Configuration actions require Matador Admin or Manage server. The setup session is bound to the member and server that opened it and expires after 15 minutes. Saved settings remain scoped to that Matator server.

### Welcome and farewell messages

Open **Community Setup → Welcome messages** or **Farewell messages**. Choose a text channel and enter the message template.

Welcome messages support \`{user}\`, \`{user_id}\` and \`{server}\`. The member-leave event only supplies the user ID, so farewell messages use \`{user_id}\` and \`{server}\` as the reliable placeholders. The Gateway events send messages automatically when members join or leave.

### CAPTCHA verification

Open **Community Setup → CAPTCHA verification → Create CAPTCHA panel**. Choose the destination channel, a safe verified role, the CAPTCHA method, and then enter the panel name, title, rules, expiry and attempt limit. Each panel has its own channel, role and challenge configuration; up to 20 active panels may be configured per Matator server.

The available Matator-native challenge methods are adapted from Bixie's Discord verification:

| Method | Member experience |
| --- | --- |
| **Private code** | Bixie opens a direct message and sends a six-digit, one-use code. The member replies in that DM. |
| **Maths challenge** | Bixie sends a small arithmetic challenge by direct message. The member replies with the result. |
| **Word sequence** | Bixie shows a word briefly in a private interaction, hides it, then asks the member to rebuild it by selecting letter buttons in the correct order. |

Challenges expire after 60–1,800 seconds. Each panel allows 1–10 attempts. A wrong answer consumes an attempt; exhausting the attempts starts a 60-second cooldown. Expired challenges cannot grant a role, and each active challenge is bound to the member, server and panel that created it. Bixie checks that the panel is still active and the reward role is still safe before assigning anything.

The verified role must not contain Admin, Manage server or Manage roles. The bot must have the Matador permissions and role hierarchy needed to assign it. The direct-message methods require the member to be able to receive DMs from the bot and Matator to deliver the corresponding private-message `MESSAGE_CREATE` events to the bot. The word-sequence method uses private buttons and does not need a DM reply.

**Access-control warning:** a successful CAPTCHA assigns the configured role; it does not automatically hide channels or edit channel permissions. Configure Matador's channel access rules separately so unverified members cannot see restricted areas. Review those rules in Matador before opening the server. This first Matator adaptation does not implement Bixie's website-only wait, Cloudflare Turnstile or website verification modes.

Existing rules-only panels from the earlier community release are recognised as legacy panels and now start the word-sequence challenge. Disable or replace any legacy panel from the same Community Setup section.

### Suggestions and member introductions

Open **Community Setup → Suggestions** or **Introductions** and choose the destination channel. Members can then use:

~~~text
/suggest
/introduce
~~~

Both commands open a private form. Suggestions are published as cards with 👍 and 👎 buttons; each member has one active vote per suggestion and may change or remove it. Moderators can accept or decline a suggestion using the card's review buttons. Closed suggestions no longer accept votes. The system retains up to 250 suggestion records per server.

Introductions are published as cards in the configured channel. Member-facing commands remain separate because ordinary members need a simple way to submit content without opening the administrator setup panel.

### Polls, events and announcements

Open **Community Setup → Community activities** to create one of the following:

- **Poll:** choose a text channel, enter a question and 2–10 unique choices separated by \`|\`, and set a duration of 1–168 hours.
- **Event:** enter a name, start and end timestamps in ISO 8601 format with an explicit UTC offset, and a location. The start must be in the future and the end must be later.
- **Announcement:** choose a text channel and enter a title and message. Bixie publishes it as a Matator card.

These features use Matador's native poll, server-event and message-card capabilities rather than Discord payloads.

### Community Test

Run the command with a feature option to exercise that feature rather than only checking its saved settings:

~~~text
/community-test feature:welcome
/community-test feature:goodbye
/community-test feature:verification
/community-test feature:suggestions
/community-test feature:introductions
/community-test feature:reaction-roles
/community-test feature:counters
/community-test feature:embed
~~~

- **Welcome / farewell:** sends the saved template to the administrator's own direct messages, rendered with their current user and server placeholders. It does not post a test message in the configured channel.
- **Verification:** starts the first active panel's real CAPTCHA method. Completing a test challenge never assigns a role.
- **Suggestions / introductions:** publishes a clearly marked temporary test card in the configured channel, then deletes that exact message. It does not create a suggestion or introduction record. If deletion fails, the response identifies the remaining test message.
- **Reaction roles:** checks the first saved panel by adding and removing Bixie's own configured reaction. Bixie's own reactions are ignored by the role handler, so no member receives or loses a role. This checks reaction API access, not the role hierarchy for a human member.
- **Counters:** runs the real counter refresh and then attempts to restore the channel names recorded before the test. The response reports any restoration failure; check those names manually if one occurs.
- **Embed:** builds a native Matator card and sends it to the administrator's direct messages rather than publishing it in a server channel.

Run `/community-test` without a feature to receive the full private, read-only diagnostic. It checks saved channels, CAPTCHA roles and settings, panel messages, Gateway/cache availability, reaction-role mappings, counter state, module handlers and the local embed-card builder.

All Community Setup and Community Test commands require Matador Admin or Manage server. Members can use `/suggest` and `/introduce` after the corresponding destination has been configured.
## Reaction roles, autoroles and counters

### Emoji reaction-role panels

Run `/role-setup` in the channel where the panel should be published. Choose a role from the native role picker, enter one Unicode emoji, and repeat for up to 15 roles. The private preview lets you add more roles or publish the panel.

When published, Bixie posts a normal Matator message and adds each configured emoji as a starter reaction. A member adding a reaction receives its mapped role; removing that reaction removes the mapped role. The message ID, channel, server, emoji and role mapping are saved in `$MATATOR_HOME/.state/role-setup.json`, so the panel continues working after a process restart. If Matador declines one of the starter reactions, the text mapping remains available and a member can add that emoji manually.

The current builder accepts Unicode emoji only. Custom server emoji are not accepted by this first version. A role is excluded from the picker if its permissions include Admin, Manage server or Manage roles. This prevents an ordinary reaction from granting elevated server control. Matador still applies its own role hierarchy and bot permission checks when Bixie assigns the role.

### Automatic join roles

Use `/autorole-add role:New Member` to add an existing role to the join-role list. New members receive the configured roles when Matator sends `MEMBER_JOIN`. Use `/autorole-remove role:New Member` to stop future assignments, or `/autorole-list` to view the current configuration.

Autoroles affect members who join after they are configured; they do not backfill roles to people already in the server. Roles with Admin, Manage server or Manage roles are excluded from automated assignment. The configuration is saved per Matator server in the same role-setup state file.

### Live channel counters

Run `/counter action:create` to create a new channel counter without selecting an existing channel. Choose a count type, label and optional channel kind (text, voice or forum). Use `/counter action:list`, `edit`, `delete` or `refresh` to manage it. `/counter-setup` is the guided alternative: choose the count type, enter a label and Matator creates a new text channel. To attach an existing channel, use `/counter-setup channel:#member-counter kind:members`.

| Kind | Example channel name | Update events |
| --- | --- | --- |
| `members` | `👥 Members: 123` | Member join, leave and member updates |
| `channels` | `💬 Channels: 18` | Channel create/delete and server updates |
| `roles` | `🎭 Roles: 12` | Server updates |

Counters use the Matator Gateway cache and update channels on member, channel and server events. Member, people, bot and role-member values require a complete member cache; if that cache is incomplete, the counter refuses to show a partial figure. Counter channels are created with view access while message/history/connect permissions are denied. Removing a counter restores its original name but keeps the channel. The SDK's documented create-channel call does not expose a category-parent parameter, so category placement is not offered in this version.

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

Tickets are Matator-native. From `/dashboard` → Tickets, configure support roles, activate ticket creation, select the public panel channel and publish or update the menu panel. Members select a category, fill in a private form and receive their own private channel. The published panel is tracked and updated in place when possible. A ticket channel includes a close button; the channel is removed if privacy permissions cannot be applied.

## Tests

Run the project checks from the repository root:

~~~bash
python -m compileall -q src tests
python -m unittest discover -s tests -v
~~~

Keep command registration scoped to `MATADOR_TEST_SERVER_ID` while developing. The Matador SDK replaces the application's registered command list when the bot starts, so do not enable global registration until the complete production catalogue is ready.


## Related toolkit: Bixie Bridge

[Bixie Bridge](/matador?doc=bridge) is a separate open-source toolkit for bot portability and API compatibility. It is not the same feature as the `/bridge` command above. The command relays messages between already-running Discord and Matator channels; the toolkit inspects bot projects and provides partial compatibility facades. See the [Bixie Bridge usage guide](BIXIE_BRIDGE.md) for install steps, examples, CLI use, current limits and external links.


## Birthday announcements

Run `/birthday action:set date:05-21` to opt in for this Matator server. Only month and day are saved; Bixie does not collect or store a birth year. Use `/birthday action:status` to inspect your own setting privately, and `/birthday action:remove` to opt out and delete it.

A server administrator can configure an announcement channel with `/birthday action:set-channel channel:#birthdays`, disable it with `/birthday action:clear-channel`, and set the local time zone with `/birthday action:set-timezone timezone:America/Bogota`. The default time zone is UTC. Bixie groups opt-in members with the same birthday into one server message and marks each local date as announced to avoid repeating it every minute. If the message send fails, the date is not marked as announced and the next worker cycle retries it.

Birthday data is separate from Discord and is stored under `$MATADOR_HOME/.state/birthdays.json`. Only administrators may configure the announcement channel or time zone; members can add or remove their own birthday.


## Native templates

`/channel-template action:list` displays the available presets. Apply one with `/channel-template action:apply template:community prefix:server`. Available presets are `minimal`, `community`, `gaming` and `support-public`. These are ordinary channels created with the server's default Matator permissions; they are not private ticket/support areas. Existing channel names are skipped and a failed API call stops the batch while reporting what was already created.

`/role-template action:list` displays role presets. Apply with `/role-template action:apply template:community`. Available presets are `minimal`, `community` and `creator`. Only low-privilege chat permissions are assigned. No Admin, Manage server, Manage roles, channel-management, or moderation permissions are granted. Existing role names are skipped.


## Private file uploads

Use `/upload-file channel:#general` from a Matator server. Bixie opens a direct message, waits for one message with up to three attachments, downloads the file bytes through Matador's file API, and republishes them in the verified destination channel. The command accepts files up to 8 MiB each and 16 MiB total. Executable extensions are rejected. The upload times out after three minutes if no message arrives. The destination is checked against the current server cache, and each public post identifies the sender by cached member display name. No Discord file IDs or storage are reused.


## Server emojis

Use `/emoji action:list` to view emoji names from Matador's current server cache. To add one, run `/emoji action:add name:bixie_wave`; Bixie opens a DM and asks for one PNG, JPEG, WebP or GIF image (maximum 5 MiB). The file bytes are downloaded through Matador's file API and then uploaded to Matador's media endpoint before the server emoji is created. GIF images are accepted for animated emojis.

Use `/emoji action:delete name:bixie_wave` to remove an emoji that exists in the cached server snapshot. Add and delete require Matador Admin or Manage server. The Matador API does not return the new emoji ID from the create route; it reports the change through SERVER_UPDATE, so Bixie explicitly says that the server cache will refresh instead of inventing an ID.


## Channel permission table

Matator channel permissions are separate from the permissions assigned to a server role. Use `/channel-permissions action:list channel:#general` to display the nine channel switches.

Examples:

```text
/channel-permissions action:status channel:#general
/channel-permissions action:status channel:#general role:@Members
/channel-permissions action:set channel:#general permission:send_messages mode:deny
/channel-permissions action:set channel:#general role:@Members permission:attach_files mode:allow
/channel-permissions action:set channel:#general role:@Members permission:manage_messages mode:inherit
```

When `role` is omitted from `action:set`, Bixie changes the `@everyone` overwrite. `allow` explicitly allows the selected permission, `deny` explicitly blocks it, and `inherit` removes only that permission bit from the channel overwrite while preserving the other channel permissions.

### Private channels

Run `/channel-permissions action:private channel:#staff role:@Staff` to deny View channel to `@everyone` and allow it for the selected role. Add more roles with `action:allow-role` and remove them with `action:remove-role`. The command also removes member-specific View channel exceptions so access follows the role allow list. Server administrators may still have access.

Use `/channel-permissions action:public channel:#staff` to restore the visibility overwrites that existed before Bixie made the channel private. Non-visibility permission bits changed separately are preserved.

### Category synchronization

A child channel can follow its parent category with `/channel-permissions action:sync-category channel:#welcome`. Bixie copies the category's role/member overwrites and records the relationship. When Matador reports a category change through `CHANNEL_CREATE`, Bixie propagates the category overwrites to registered child channels. Use `action:unsync-category` to stop following the category without changing the current overwrites.

A manual permission change on a synced child channel breaks its category sync, just as a separate channel override should no longer be overwritten by later category edits. To follow the category again, run `action:sync-category` again.

The saved private access lists and category-sync relationships are stored separately in `$MATATOR_HOME/.state/channel-permissions.json`. Bixie sends overwrites through Matador's native `allow` and `deny` masks; it does not modify the server-wide role permission table.
