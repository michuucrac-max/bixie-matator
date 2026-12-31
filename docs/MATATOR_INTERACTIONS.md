# Matator interactions: implementation contract

This guide records the current interaction contract used by the community-maintained `matador-chat` SDK and the rules Bixie Matator follows. The SDK is unofficial and is maintained independently of the Matador platform.

## Version and source references

Bixie Matator currently depends on:

```text
matador-chat>=0.5.0,<0.6.0
```

The current dependency range already includes the SDK 0.5.0 release. Do not change the SDK pin simply because an interaction failed; first identify whether the failure is command registration, an incoming Gateway event, a handler lookup, an invalid response payload, an expired interaction, or a Matator permission/API rejection.

Use the following sources when the SDK or platform changes:

- [matador-chat API documentation](https://github.com/Bjarnos/matador-chat/blob/main/docs/api.md)
- [matador-chat Bot and Interaction implementation](https://github.com/Bjarnos/matador-chat/blob/main/matador/bot.py)
- [matador-chat API implementation](https://github.com/Bjarnos/matador-chat/blob/main/matador/api.py)
- [December 31, 2026 OpenAPI corrections](https://github.com/Bjarnos/matador-chat/commit/a06b675749c2653cbe5639db9b917ea5703e153a)
- [matador-chat 0.5.0 release](https://github.com/Bjarnos/matador-chat/commit/d2f5da9ef5bac503733cfe06a1d48899428b616c)

These are SDK/API references, not a statement that Bixie or the SDK is an official Matador integration.

## How an interaction reaches a handler

Matador sends commands and component actions through the Gateway event `INTERACTION`. The SDK builds an `Interaction` object and dispatches it by `kind` and `name`.

| Incoming kind | Bixie registration | Values available to the handler |
|---|---|---|
| `command` | `@bot.command("name", ...)` | Named option arguments passed to the callback |
| `button` | `@bot.button("id")` | `interaction.argument` contains the suffix after the first colon |
| `menu` | `@bot.menu("id")` | `interaction.values` is the list of selected values |
| `form` | `@bot.form("id")` | `interaction.options` contains submitted field values |
| `suggest` | `@bot.suggest("command")` | `interaction.typing` and the partially typed `interaction.options` |

The SDK first tries the exact component ID, then the part before the first colon. This supports IDs such as `bixie_panel_action:session-id` with one reusable handler registered as `@bot.menu("bixie_panel_action")`. Keep the suffix as opaque session data and verify the user and Matator server before changing state.

The SDK does not turn a message event into a button or menu callback. Use a native decorator for a component. Use `@bot.on("MESSAGE_CREATE")` only when the feature genuinely reacts to a new message.

## The five-second response rule

A command, button, menu or form must receive its initial interaction response within five seconds. For an operation that may take longer, defer it first. Matador allows the real response to be sent with PATCH within fifteen minutes.

### Slow command: private deferred response

```python
await interaction.wait(
    content="Working on your request…",
    private=True,
)

try:
    result = await perform_slow_matator_operation()
except Exception:
    log.exception("The operation failed.")
    await interaction.edit("The operation could not be completed.")
    return

await interaction.edit(f"Finished: {result}")
```

### Slow menu or button: defer the original message update

```python
await interaction.wait(
    content="Saving your selection…",
    update=True,
)

try:
    result = await save_selection()
except Exception:
    log.exception("Could not save the component selection.")
    await interaction.edit(
        "The selection could not be saved.",
        cards=[],
        menus=[],
        buttons=[],
    )
    return

await interaction.edit(
    "Selection saved.",
    cards=[result["card"]],
    menus=result.get("menus", []),
    buttons=[],
)
```

The `update=True` flag belongs on the initial POST made by `interaction.wait`. It preserves the intent to update the message that contained the component. The final `interaction.edit` is a PATCH; it supports `content`, `cards`, `buttons` and `menus`, but not `private`, `wait`, `update`, `form` or `choices`.

After `interaction.wait`, do not call `interaction.reply` or `interaction.update` for that same interaction. Use `interaction.edit` for its final result. A second reply attempts to answer an interaction that has already been acknowledged. If the final PATCH cannot update the component, send a separate channel message as a fallback; do not answer the same interaction a second time.

Use `interaction.update(...)` without deferring only for a short operation that can reliably finish within the initial response window. `interaction.reply(...)` is for the first response when no acknowledgement has been sent.

## Native component payloads

A Matator message can contain up to 10 cards, 25 buttons and 5 menus. A menu has an ID, a hint and a list of value/label choices:

```python
await bot.messages.send(
    channel_id,
    "Choose an action:",
    menus=[{
        "id": "bixie_example_action:session",
        "hint": "Choose an action",
        "choices": [
            {"value": "save", "label": "Save"},
            {"value": "cancel", "label": "Cancel"},
        ],
    }],
)
```

A menu selection is read from `interaction.values`. The suffix after the first colon is read from `interaction.argument`.

A form is opened by answering an interaction with `form={...}` (or `interaction.show_form(...)`) and handled with `@bot.form("form-id")`. The current API reference says all fields of a form have to be filled in. Do not mark a field as conceptually optional and then assume Matator will submit an omitted value. Use a clear "Skip/None" choice, a separate menu, or a short follow-up step instead.

For a live autocomplete/suggestion response, use `@bot.suggest("command")` and `interaction.suggest([...])`; a normal menu is not an autocomplete response.

## Text-input sessions are separate from component forms

Bixie has a guided chat-input helper in `src/bixie_matator/chat_input.py`. It asks questions by sending ordinary messages and waits for matching `MESSAGE_CREATE` events from the same user and channel.

This is not a Matator form interaction. It requires the bot's **Message content** setting to be enabled if Bixie must read free-form text that does not otherwise mention the bot or arrive by direct message. The SDK documentation explains that without Message content, many ordinary server messages arrive with empty content. The session helper also scopes answers to the user and channel and has a finite timeout.

For workflows that can be represented by required fields, native forms may be a better fit. For optional or multi-step workflows, menus and chat-input sessions can be more appropriate. Do not assume a form supports omitted optional values.

## Command registration and startup

When a Matator bot starts with command definitions, the SDK replaces the app's entire command list. Bixie must therefore register the complete Matator command catalogue centrally through `commands/registry.py` and call `register_all_commands(bot)` exactly once.

Typed chat commands require an `about` description of 1–100 characters. Keep command names and option names within the platform's supported format; descriptions and option types must be valid Matator definitions, not copied Discord application-command schema.

Keep `MATATOR_TEST_SERVER_ID` set during development and `MATATOR_ALLOW_GLOBAL_COMMANDS=false`. Do not test an incomplete catalogue through global registration.

## Gateway settings and permissions

The following developer-portal settings affect the events and data Bixie can use:

| Setting | Why Bixie may need it |
|---|---|
| Message content | Needed for guided chat-input steps that wait for ordinary text messages in a server channel |
| Server members | Needed for complete member/role pickers, role checks and accurate member counters |
| Presence | Only needed by features that actually display member presence |

The bot must also have the relevant Matator permissions in the destination channel/server. A command appearing in the command picker does not prove that the bot can perform the resulting API operation. Recheck permission data from the Matator interaction and allow the Matator API/role hierarchy to be the final authority.

Respect API rate limits. The current SDK handles its documented retry behaviour for rate-limit responses, but handlers should still catch `matador.ApiError`, log the HTTP status, and return a useful message without exposing tokens or private payload values. Some API validation errors may be plain text rather than JSON.

## Bixie changes from this review

The interaction audit found several operations that could call a remote API before acknowledging the interaction. These handlers now defer before the slow operation and edit the acknowledged response afterwards:

- `/suggest` and `/introduce`: acknowledge before opening a direct-message channel.
- CAPTCHA dropdown completion: acknowledge the component before assigning the verified role.
- Suggestion vote/review menus: defer the component update before changing the saved record, then edit the original card.
- `/counter-setup` with a selected channel, the existing-channel counter menu and `/counter-remove`: defer before renaming channels.
- Embed publish menu: defer before publishing the card.
- The application listens for `INTERACTION` and logs only the kind, route name and whether Bixie has a matching handler. It deliberately does not log tokens, submitted form values or message content.

## Verifying interactions

The repository's tests exercise the SDK's callback routing and fake Matator APIs. They are useful for checking registration, state changes, response flow and failure handling, but they are not a live Matator account test.

When diagnosing a live issue, inspect the Altare process logs for:

- `Matator interaction received`: confirms a Gateway interaction reached Bixie's diagnostic listener.
- `registered=True`: confirms the incoming component/command name resolves to a registered Bixie handler.
- `registered=False`: the incoming name or component prefix has no handler in the running process.
- `Handler ... failed`: the SDK started a callback but the callback raised an exception.
- `Matador rejected ... (HTTP ...)`: the handler ran, but the API rejected the requested operation.

If an interaction never appears in these logs, inspect command installation, app/server selection and Gateway connection before changing the callback logic. If it appears with `registered=True` but no action completes, inspect the handler's acknowledgement deadline, response type, payload shape, permission check and API error.

After updating code, restart the Altare process so the new command catalogue and Gateway handlers are loaded. A successful local/CI test is not proof that the live bot can act in a real Matator server.
