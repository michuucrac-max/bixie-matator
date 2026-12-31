# Migración del catálogo Discord de Bixie a Matator

> Bixie Matator es una implementación comunitaria independiente y no oficial. Este documento describe una migración entre aplicaciones separadas; no implica integración oficial ni compatibilidad idéntica entre plataformas.

## Fuente revisada

El catálogo de origen es `michuucrac-max/bixie-cmds`, rama `main`:

- `catalog/manifest.json`: declara diez secciones.
- `catalog/base-commands.json`: contiene 30 comandos Slash base y sus opciones.
- `catalog/sections/*.json`: registra rutas de dashboard, comandos independientes y módulos personales.
- Los JSON organizan nombres y rutas; la lógica real sigue en los controladores del repositorio Bixie Discord.

Las diez secciones son Comunidad, Seguridad, Roles, Experiencia y niveles, Tickets, Servidor, Herramientas, Economía, Social y Funciones personales.

## Catálogo base de Discord: 30 comandos

| Comando de origen | Opciones o subcomandos del catálogo |
|---|---|
| `/help` | Ayuda interactiva |
| `/dashboard` | Panel privado de servidor |
| `/embed` | Editor de embeds |
| `/autoreact` | `add`, `remove`, `list` |
| `/verification` | `setup`, `disable`, `status`, `panel` |
| `/bump-reminder` | Consulta del próximo recordatorio |
| `/register` | Registro en el directorio Bixie |
| `/bump` | Destacar un servidor en el directorio Bixie |
| `/profile` | Perfil propio o de otro miembro |
| `/voice` | `join`, `leave` |
| `/invite` | Generación de enlace de invitación |
| `/leaderboard` | Clasificación por XP y nivel |
| `/rank` | Rango de un miembro |
| `/ping` | Latencia |
| `/placeholders` | Variables para mensajes |
| `/upload-file` | Guardar un adjunto y devolver su enlace |
| `/security-config` | Configuración de Honeypot y anti-spam |
| `/tag-role` | `set`, `disable` |
| `/rankup` | `enable`, `disable`, `status` |
| `/interactionrole` | Panel de roles por reacción |
| `/giveaway` | `start`, `end` |
| `/alliances` | Configuración de alianzas |
| `/community` | `test` |
| `/security` | Centro de seguridad |
| `/experience` | Configuración de XP y niveles |
| `/server` | Directorio e identidad del servidor |
| `/tools` | Herramientas del servidor |
| `/economy` | Panel de economía |
| `/social` | Centro Social |
| `/bridge` | `setup`, `status`, `disconnect` |

## Rutas por sección

Estos nombres provienen de `commands.standalone` y `commands.dashboardRoutes` en los diez JSON de sección. Algunos se repiten en el catálogo base; no deben contarse como comandos nuevos automáticamente.

| Sección | Rutas independientes registradas |
|---|---|
| Comunidad | `bump`, `register`, `invites`, `anonymous`, `confess`, `suggestion`, `server-info`, `community`, `giveaway`, `automessage`, `birthday`, `babel` |
| Seguridad | `security`, `report`, `purge`, `purgeall`, `mod` |
| Roles | `roles`, `role-schedule` |
| Experiencia | `experience`, `rank`, `leaderboard`, `rankup` |
| Tickets | `tickets` |
| Servidor | `server`, `bump-reminder`, `botprofile`, `voice-rooms` |
| Herramientas | `dashboard`, `help`, `ping`, `invite`, `embed`, `voice`, `afk-embed`, `upload-file`, `placeholders`, `tools`, `channel-template`, `role-template`, `emoji`, `bridge` |
| Economía | `balance`, `inventory`, `daily`, `shop`, `buy`, `sell`, `bank`, `work`, `missions`, `collection`, `use`, `upgrade`, `boost`, `wordgame`, `mine`, `archery`, `fish`, `gather`, `coin-leaderboard`, `craft`, `auction`, `crime`, `prank`, `courier`, `vault`, `museum`, `economy` |
| Social | `profile`, `avatar`, `social`, `race`, `profile-customize`, `bixie-customize` |
| Personal | `tts`, `interactions` |

Los módulos personales también declaran `tts` e `interactions` como módulos, no como rutas de dashboard. Las rutas de dashboard registradas por el manifiesto son: Comunidad (`community`, `giveaway`, `invites`), Seguridad (`security`), Roles (`roles`), Experiencia (`experience`, `rankup`), Tickets (`tickets`), Servidor (`server`), Herramientas (`dashboard`, `help`, `ping`, `invite`, `embed`, `voice`, `afk-embed`, `upload-file`, `placeholders`, `tools`, `channel-template`, `role-template`, `emoji`, `bridge`) y Economía (`economy`).

## Cobertura comprobada en Bixie Matator

La implementación Matator actual registra un catálogo propio desde `src/bixie_matator/commands/registry.py`. No importa el catálogo Discord ni sus definiciones. La cobertura observada en el repositorio es:

| Área | Implementación Matator existente | Estado de paridad |
|---|---|---|
| Base y diagnóstico | `/ping`, `/about`, `/help`, `/status` | Parcial; falta un panel central de administración |
| Embeds | `/embed`, editor por pasos y publicación de tarjetas nativas | Adaptado |
| Comunidad | `/community-setup`, `/community-test`, `/suggest`, `/introduce`, `/birthday`; mensajes de bienvenida/despedida, CAPTCHA, encuestas, eventos y cumpleaños optativos (solo mes/día) | Parcial; sorteos y automatizaciones adicionales siguen pendientes |
| Seguridad | `/security`, `/security-config`, `/mod`, `/report` más CAPTCHA de Community Setup | Parcial; ya hay filtros nativos anti-spam, enlaces, invitaciones, mayúsculas, menciones, palabras bloqueadas, Honeypot, advertencias, timeouts, kick/ban/unban, purge limitado y reportes. Faltan detección avanzada de raids, medidas coordinadas y controles de riesgo adicionales |
| Roles | `/roles`, `/role-create`, `/role-rename`, `/role-delete`, `/role-assign`, `/role-remove`, `/role-setup`, `/autorole-add`, `/autorole-remove`, `/autorole-list`, `/role-schedule`, `/role-template` | Parcial; falta la asignación basada en etiquetas; plantillas solo conceden permisos de bajo privilegio |
| Contadores | `/counter-setup`, `/counter-remove`; miembros, canales y roles | Adaptado con límites de caché documentados |
| Importación y relay | `/import`, `/bridge` | Adaptado a la arquitectura de dos procesos |
| Experiencia y niveles | `/experience`, `/rankup`, `/rank`, `/leaderboard`; XP desde `MESSAGE_CREATE` con cooldown, niveles por servidor y anuncios opcionales | Parcial; faltan recompensas y roles automáticos por nivel |
| Tickets | Sin comandos nativos equivalentes | Pendiente |
| Economía | Sin comandos nativos equivalentes | Pendiente |
| Social y perfiles | `/profile` muestra el perfil básico local, roles en caché y nivel/XP | Parcial; personalización, seguidores, novedades y conexiones sociales siguen pendientes |
| TTS e interacciones personales | Sin equivalencia Matator validada | Pendiente de viabilidad; voz no debe simularse con mensajes de texto |
| Directorio y bump global | No existe una equivalencia local demostrada para el servicio de directorio Bixie | Requiere servicio compartido explícito |
| Herramientas adicionales | `/placeholders`, `/server`, `/channel-template`, `/role-template`, `/channel-permissions`, `/upload-file`, `/emoji`; tabla independiente de permisos por canal y sincronización con categorías | Parcial; la lista de emojis depende del último SERVER_UPDATE recibido por la caché |

## Regla de migración: lógica de aplicación, no API de Discord

1. **Comandos nativos:** usar `@bot.command`, `@bot.menu`, los eventos Gateway de Matator y los métodos del SDK Matator fijado por el proyecto. No copiar builders, payloads, tipos de canal ni bitfields de Discord.
2. **Un catálogo por plataforma:** el registro Discord sigue en `bixie-cmds`; el registro Matator sigue en `src/bixie_matator/commands/registry.py`. Los nombres pueden coincidir cuando sean claros, pero las definiciones y adaptadores no se comparten.
3. **Permisos:** verificar el contexto Matator y denegar si faltan datos. Traducir permisos por nombre y revisar jerarquía; nunca reutilizar enteros de permisos Discord.
4. **Datos:** guardar configuración bajo `$MATATOR_HOME/.state/`, separada por ID de servidor Matator. No mezclar la base de Discord ni reutilizar IDs de Discord como claves Matator.
5. **Interfaz:** preferir menús, formularios breves y tarjetas nativas. Cada acción debe guardar, editar, probar o informar un error real; no publicar controles de muestra sin controlador.
6. **Pruebas:** cada módulo necesita pruebas de registro, permisos, persistencia, eventos, operaciones fallidas y límites de caché. Un diagnóstico de configuración no equivale a una prueba de ejecución.
7. **Despliegue seguro:** mantener `MATADOR_TEST_SERVER_ID` y `MATADOR_ALLOW_GLOBAL_COMMANDS=false` durante el desarrollo. Revisar el catálogo completo antes de habilitar registros globales.

## Uso correcto de Bixie Bridge

Bixie Bridge 0.4.0 es una herramienta de análisis y compatibilidad parcial, no un convertidor completo de comandos. Su CLI puede inspeccionar proyectos y emitir un preflight. Sus facades discord.js y discord.py solo implementan subconjuntos; el driver Matador tiene pruebas con transportes simulados, no certificación E2E con una cuenta real.

Para este proyecto, Bridge se utiliza como referencia para:
- inventariar llamadas y eventos de origen;
- separar funciones parciales, revisables y no soportadas;
- reutilizar traductores de datos solo cuando sus campos sean compatibles;
- transferir archivos únicamente cuando existan callbacks nativos de descarga y carga;
- documentar las funciones que requieren una implementación Matator específica.

No debe enrutar las operaciones normales de Bixie Matator a través de la facade de Discord. Las funciones de Matator deben llamar al SDK nativo directamente.

## Orden recomendado

1. Dashboard Matator central, con accesos a las funciones que realmente existen y estado honesto de las que aún faltan.
2. Seguridad: ampliar diagnóstico, filtros anti-spam/Honeypot y moderación nativa; después añadir detección de raids y controles coordinados, siempre con medidas conservadoras.
3. Herramientas y comunidad: autorreacciones, automatizaciones, cumpleaños, invitaciones y sorteos.
4. Experiencia: comandos básicos de XP, niveles y clasificación ya añadidos; siguen pendientes recompensas y roles automáticos.
5. Tickets y solicitudes.
6. Economía segura, tienda, banco, trabajos, misiones, objetos y colecciones.
7. Social, perfiles e interacciones no dependientes de funciones no disponibles.
8. Funciones de voz, archivos, emojis, directorio y cualquier otra capacidad que supere pruebas de API reales.

No se trasladarán mecánicas de apuestas ni funciones que dependan de apuestas con moneda virtual. Las partes que no tengan API nativa verificada se etiquetarán como no disponibles, no se publicarán como si funcionaran. La autorreacción de Matator usa `MESSAGE_CREATE` y `bot.messages.react`, con hasta 100 reglas por servidor y máximo tres reacciones por mensaje.
