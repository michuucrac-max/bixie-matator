# BixiePL plugin manager

Bixie Matator integrates the separate [BixiePL package](https://github.com/michuucrac-max/bixiepl) as its plugin manager.

## Plugin location and layout

Place each reviewed extension in its own directory below the Matator data home:

```text
$MATATOR_HOME/
  plugins/
    hello_world/
      plugin.json
      plugin.py
  .state/
    plugins.json
    plugin-data/
      hello_world/
        store.json
```

The folder name must exactly match the plugin id in `plugin.json`. The manifest declares the extension version, BixiePL API version, minimum SDK version, dependencies and capabilities. The `examples/hello-world` folder in BixiePL is a minimal working example.

## Management commands

Only verified Bixie developers can manage plugins. The allowed IDs are injected by the Discord-side launcher from its verified developer list. The protected environment variable `MATATOR_PLUGIN_ADMIN_IDS` can explicitly override that list.

Use `/plugins` or `b;plugins`:

| Action | Purpose |
| --- | --- |
| `list` | Discover installed plugins and show their approval and activation state. |
| `info` | Inspect a plugin's manifest, dependencies and declared capabilities. |
| `approve` | Mark reviewed source as trusted. |
| `enable` | Enable the approved plugin in the current Matator server. |
| `disable` | Disable it in the current server and unload it when no server still uses it. |
| `reload` | Reload an approved, active plugin. |
| `revoke` | Revoke trust and unload the plugin. Active dependants must be disabled first. |

Recommended order:

1. Add the plugin folder under `$MATATOR_HOME/plugins/<plugin_id>`.
2. Review every source file and dependency. Do not approve code from an unknown publisher.
3. Run `b;plugins` and inspect it with `b;plugins info <plugin_id>`.
4. Approve it with `b;plugins approve <plugin_id>`.
5. Enable it in the intended server with `b;plugins enable <plugin_id>`.

Slash commands are also available through the native Matator command picker. A plugin registered with the `commands` capability can add both slash and text-prefix routes because Matator's prefix router dispatches registered command handlers.

## Extension API

A plugin's synchronous `setup(context)` registers its handlers. The supported helpers are:

- `context.command(name, description, options=...)`
- `context.button(id)`, `context.menu(id)`, `context.form(id)`
- `context.suggest(command_name)`
- `context.on(event_name)`
- `context.task(name, interval_seconds=..., callback=...)`
- `context.storage`, with global or per-server keys
- `context.on_shutdown(callback)`

Declare the relevant capability in the manifest. Scheduled task intervals must be between 15 seconds and 24 hours. Plugin data is namespaced by plugin id and server id. The optional `context.bot` attribute is a limited registration facade with the same capability checks; it is not the raw SDK bot or manager.

## Compatibility and registration

The manager loads approved and enabled plugins before Matator's initial SDK command registration. Runtime enable, disable and reload operations synchronise the complete command catalogue, not only the plugin commands. This is required because the community `matador-chat` SDK replaces the application's command list when it registers commands.

Keep `MATADOR_TEST_SERVER_ID` set during development. Do not test an incomplete command catalogue using global registration.

## Security and platform limits

Plugin approval is a trust decision, **not a Python sandbox**. Plugins execute inside the Matator Python process and can access its environment and APIs available to that process. BixiePL does not expose the raw SDK bot or manager through the public plugin context: `context.bot` is a limited registration facade, and its methods enforce declared capabilities. This is an API guardrail against accidental access, not protection against malicious Python; plugins can still use introspection or import modules directly. Only install and approve reviewed source. Approval is bound to a SHA-256 fingerprint; changing source requires a fresh review.

Scheduled tasks track their health, use progressive backoff after exceptions, and stop after five consecutive failures. Reload the plugin to retry a stopped task. Synchronous task callbacks still run on Matator's event loop and must remain short; task supervision is not a CPU or memory sandbox.

BixiePL does not bypass Matator server permissions, bot permissions, account restrictions, platform feature flags, or server-side API access controls. It can expose API and SDK functionality that Matator supports but Bixie Matator has not yet integrated. It cannot make unsupported platform features available or grant additional rights.

The first release uses local plugin folders and has no automatic arbitrary-URL installer. This avoids executing unreviewed remote code during normal startup. Plugin folders are not removed when disabled or revoked; revoke removes trust and activation state, not the local source files.
