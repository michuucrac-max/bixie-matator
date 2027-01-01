# Comparación de comandos: Bixie Discord y Bixie Matator

> Bixie Matator es una implementación comunitaria separada y no oficial. Compartir nombres o flujos no significa que use la API de Discord ni que tenga las mismas capacidades.

## Fuentes contrastadas

- Catálogo independiente de comandos de Discord: [bixie-cmds/catalog](https://github.com/michuucrac-max/bixie-cmds/tree/main/catalog), especialmente `base-commands.json`, `manifest.json` y `sections/*.json`.
- Implementaciones reales de Discord: [Bixie Discord](https://github.com/michuucrac-max/bixie), en particular `communityFeatures.js`, `moderationFeatures.js`, `ticketFeatures.js`, `serverToolsFeatures.js`, `economyFeatures.js`, `scheduledRoleFeatures.js` y `temporaryVoiceFeatures.js`.
- Registro real de Matator: `src/bixie_matator/commands/registry.py` y los módulos de `src/bixie_matator/commands/`.
- SDK nativo fijado: [matador-chat v0.5.0](https://github.com/Bjarnos/matador-chat/tree/v0.5.0).

El catálogo Discord contiene 30 comandos base y diez secciones funcionales. Matator mantiene su propio registro —actualmente 61 comandos— y este documento es un mapa de paridad, no un catálogo compartido.

## Comandos registrados en Matator

Las acciones entre paréntesis son los valores canónicos de los selectores. Nombres y acciones siguen el estilo del catálogo Discord cuando existe una equivalencia; las explicaciones, validaciones y respuestas se mantienen en español.

| Área | Comandos Matator | Estado respecto a Discord |
|---|---|---|
| Panel y utilidades | `/dashboard`, `/tools`, `/social`, `/help`, `/ping`, `/about`, `/status`, `/server`, `/placeholders` | Adaptación nativa. El panel presenta las funciones realmente disponibles, no replica la interfaz Discord. |
| Comunidad | `/community-setup`, `/community-test`, `/community` (`test`), `/verification` (`setup`, `status`, `panel`, `disable`), `/giveaway` (`start`, `end`, `list`), `/automessage` (`add`, `edit`, `remove`, `list`), `/anonymous`, `/confess`, `/suggest`, `/introduce`, `/birthday` (`set`, `remove`, `status`, `set-channel`, `clear-channel`, `set-timezone`) | Parcial. Incluye bienvenida/despedida, CAPTCHA, mensajes anónimos, confesiones, respuestas automáticas, sorteos gratuitos, sugerencias, presentaciones, encuestas, eventos y avisos de cumpleaños; faltan el directorio global, Torre de Babel y otras funciones del catálogo Discord. |
| Seguridad | `/security`, `/security-config`, `/security-toggle` (`enable`, `disable`), `/mod` (`warn`, `warnings`, `clear-warnings`, `timeout`, `untimeout`, `kick`, `ban`, `unban`, `purge`, `reports`, `resolve-report`), `/report`, `/autoreact` (`add`, `remove`, `list`) | Parcial. Hay filtros y moderación nativos, pero no todas las medidas avanzadas de Discord. La automatización de seguridad de Matator no aplica bans automáticos: elimina el mensaje detectado y registra el motivo. |
| Roles y permisos | `/roles`, `/role-create`, `/role-rename`, `/role-delete`, `/role-assign`, `/role-remove`, `/role-setup`, `/interactionrole`, `/autorole-add`, `/autorole-remove`, `/autorole-list`, `/role-schedule` (`add`, `remove`, `list`, `cancel`), `/channel-permissions`, `/role-template` (`list`, `apply`) | Parcial. Tiene CRUD y asignación, paneles por reacción con emoji Unicode y roles de entrada; no tiene todos los disparadores de actividad/etiquetas ni roles-recompensa de Discord. |
| Experiencia | `/experience` (`status`, `enable`, `disable`, `set-channel`, `clear-channel`, `add-reward`, `remove-reward`, `list-rewards`), `/rankup` (`enable`, `disable`, `status`), `/rank`, `/leaderboard` | Parcial. XP, niveles y clasificación local por servidor, avisos de subida y recompensas de rol configuradas por nivel mediante la API nativa Matator; se excluyen roles privilegiados. |
| Tickets | `/ticket` (`open`, `close`, `status`) y panel público desde `/dashboard` → Tickets | Adaptado al modelo Matator: publica/actualiza panel, selector de tipo, formulario y canal privado; el cierre verifica propietario o soporte. |
| Contadores | `/counter` (`create`, `edit`, `list`, `delete`, `refresh`), `/counter-setup`, `/counter-remove` | Adaptado. Crea canales automáticamente y restaura el nombre al retirar el contador. Las métricas de miembros dependen de una caché Gateway completa. |
| Herramientas | `/tools`, `/embed`, `/emoji`, `/upload-file`, `/channel-template`, `/import`, `/invite`, `/invites` | Adaptación parcial. Las APIs y limitaciones son las nativas de Matator; `/invite` crea una invitación al servidor, no un enlace OAuth para invitar el bot. |
| Voz | `/voice` (`join`, `leave`, `status`), `/voice-rooms` (`setup`, `status`, `disable`, `invite`, `remove-member`, `delete`) | Adaptado parcialmente. Puede crear canales de voz públicos y privados, conceder acceso a un máximo de 25 invitados y limpiar salas sin ocupantes durante la ejecución del proceso. No puede colocar la sala bajo una categoría ni mover obligatoriamente a un usuario a la llamada: el SDK indica que el usuario debe unirse por sí mismo. |
| Torre global | `/babel` | Adaptado mediante el endpoint autenticado de Bixie Relay. Los bloques Matator se escriben en el mismo almacenamiento global que la web; un identificador seudónimo estable respeta el cooldown global sin enlazar el ID Matator al ID Discord. La contribución exige un par Bridge activo. |
| Relay | `/bridge` (`setup`, `status`, `disconnect`) | Adaptado parcialmente. Relay mueve texto entre un canal de Discord y uno de Matator; no incluye adjuntos, embeds, reacciones, ediciones ni hilos. |
| Economía | `/economy` (`balance`, `work`, `daily`, `inventory`, `shop`, `buy`, `history`, `grant`) | Parcial y local por servidor. No equivale al sistema global de Bolts de Discord; banco, colecciones, fabricación, misiones, mejoras y otras mecánicas siguen pendientes. |
| Perfil y Social | `/profile`, `/social` | Parcial. `/social` abre el centro Matator con acceso al perfil básico y consulta por ID; no incluye personalización del perfil, seguidores ni novedades sociales. |

## Funciones del catálogo Discord sin equivalente completo

| Comando o módulo Discord | Situación en Matator |
|---|---|
| `/voice` y `/voice-rooms` | `/voice action:join channel:#voice` conecta a Bixie a un canal de voz existente; `status` consulta la llamada activa y `leave` la termina. `/voice-rooms` conserva el panel para crear salas temporales públicas o privadas, administrar invitados y limpiar salas vacías. | `/voice` usa WebRTC nativo del SDK, pero requiere instalar manualmente el extra opcional `matador-chat[voice]`. El gestor automático de Bixie instala únicamente las dependencias básicas para evitar fallos de espacio durante el arranque. Matator permite una sola llamada por bot y el SDK no puede escuchar a los demás participantes; no equivale a TTS ni transcripción. Las salas temporales no admiten categoría padre ni movimiento forzado del miembro. |
| `/tag-role` | Sigue pendiente. Discord usa `member.user.primaryGuild.identity_guild_id` y `identity_enabled`; el SDK Matator 0.5.0 no expone esos datos de identidad de servidor primario en `Member`/`User`. `Servers.set_tag` configura la etiqueta del propio servidor y no reemplaza la lectura del estado de etiqueta de cada usuario. |
| `/bump`, `/bump-reminder`, `/register`, `server-info` | Requieren el servicio compartido/directorio de Bixie; no están disponibles como equivalentes locales. |
| `/alliances` | Pendiente; requiere un flujo compartido de invitaciones y validación de servidores Discord. |
| `botprofile`, `avatar`, `race`, `profile-customize`, `bixie-customize` | No equivalentes para personalizar perfiles de miembros. El banner global del bot Bixie sí se sincroniza desde el adjunto existente de Discord mediante el campo nativo `banner` de `PATCH /me`; esto no habilita personalización de perfiles de miembros. |
| `tts`, `interactions` | Sin equivalencia Matator validada; voz e interacciones personales no se simulan con texto. |
| Economía avanzada de Discord | Gran parte del catálogo todavía no está portada. Las mecánicas basadas en apuestas se excluyen; las demás funciones requieren implementación y pruebas propias. |

## Estilo de comandos y compatibilidad

- Los nombres públicos que tienen equivalente se mantienen cerca del catálogo Discord (`/interactionrole`, `/community`, `/ticket`, `/bridge`, `/autoreact`).
- Los valores de opciones usan identificadores de estilo Discord en inglés: `add`, `remove`, `enable`, `disable`, `status`, `setup`, `open`, `close`, `create`, `delete`, etc. Las descripciones, validaciones y respuestas permanecen en español.
- Se conservan alias antiguos en español en los handlers donde ya existían, para no romper flujos o llamadas anteriores.
- No se copian builders, eventos, bitfields ni payloads de Discord. Cada comando usa `@bot.command`, `@bot.menu`, formularios y métodos nativos del SDK Matator.
- El registro Discord sigue en `bixie-cmds`; Matator registra únicamente sus comandos desde `registry.py`. No sincronizar ni mezclar estos catálogos.
- Los permisos y el almacenamiento se validan en el contexto Matator. No reutilizar IDs ni permisos Discord como datos nativos.

## Límites técnicos que afectan la paridad

1. `matador-chat==0.5.0` crea canales con `bot.channels.create(server_id, name=..., kind=...)`; la API documentada no proporciona un argumento de categoría padre en esa operación.
2. Los contadores de miembros y roles requieren que Matator envíe la lista completa de miembros por Gateway. Sin ella, los contadores no deben mostrar números parciales.
3. El sistema de tickets conserva panel y registros por servidor Matator. No reutiliza canales, IDs o base de datos del bot de Discord.
4. Relay solo intercambia mensajes de texto en su versión actual; no debe presentarse como una sincronización completa de canales.
5. `/invite` y `/invites` operan sobre invitaciones al servidor Matator. No equivalen a construir el enlace OAuth de invitación del bot.

## Regla para futuras migraciones

Antes de marcar un comando como equivalente, comparar el handler real de Discord, el handler Matator, permisos, almacenamiento, respuesta ante errores y pruebas. Si una API no ofrece la operación necesaria, documentar la diferencia y no publicar un control ficticio. Mantener los dos registros de comandos independientes.