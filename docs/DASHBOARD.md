# Dashboard web de Bixie Matator

## Dirección y responsabilidad

El dashboard se publica en:

https://bixiematator.go.altare.global

Es una aplicación web independiente del dashboard Discord. Usa la autenticación OAuth de Matator, consulta la lista de servidores accesibles para esa cuenta y realiza las acciones mediante la API nativa del bot Matator.

Bixie Hub tiene el botón de entrada, pero no inicia sesión, no mantiene la sesión de Matator y no recibe los permisos ni los datos del servidor.

## Flujo de acceso

1. Abre Matator desde Bixie Hub o directamente desde su dominio.
2. Inicia sesión mediante el flujo OAuth configurado para Matator.
3. Matator solicita la identidad y los servidores disponibles para esa cuenta.
4. El servidor web filtra la lista para mostrar solo los espacios de los que el usuario es propietario o donde tiene permisos administrativos compatibles.
5. El usuario elige explícitamente el servidor que desea administrar.
6. El dashboard carga la configuración de ese servidor.

El primer servidor de la lista no se selecciona automáticamente. El selector inicial incluye búsqueda por nombre. Una vez dentro, el encabezado permite cambiar de servidor o volver a la lista sin cerrar sesión.

## Secciones

| Área | Funciones |
| --- | --- |
| Inicio y servidor | Resumen, datos del servidor y diagnósticos. |
| Comunidad | Bienvenida, despedida, sugerencias, mensajes anónimos, confesiones, encuestas, eventos y anuncios. |
| Seguridad | Reglas, umbrales, excepciones, Honeypot y verificaciones. |
| Experiencia | XP, avisos, recompensas por nivel. |
| Tickets | Configuración, tipos, panel público, cola y cierre. |
| Economía | Configuración y elementos de la tienda del servidor. |
| Automatización | Autorreacciones y respuestas automáticas por canal. |
| Cumpleaños | Canal de publicación y zona horaria. |
| Roles | Roles, autorroles, paneles de reacción y asignación/retirada a miembros. |
| Programación de roles | Entregas o retiradas programadas y cancelación. |
| Plantillas | Creación de categorías/canales o roles mediante plantillas seguras. |
| Invitaciones | Consulta y creación de invitaciones del servidor Matator. |
| Canales | Crear, renombrar y eliminar canales o categorías. |
| Sorteos | Sorteos gratuitos, revisión y finalización. |
| Embeds | Composición de tarjetas y publicación. |
| Emojis | Carga y eliminación de emojis compatibles. |
| Voz temporal | Publicación/desactivación del panel y consulta de salas registradas. |
| Bridge / Relay | Conexión o desconexión entre canales de Discord y Matator. |
| Importación Discord | Vista previa y copia de estructura compatible de roles y canales. |
| Archivos | Envío de archivos con límites y validación. |
| Diagnósticos | Estado de servicios y datos redactados. |

La lista exacta de módulos visibles se construye desde el catálogo NAV en src/bixie_matator/static/dashboard.js. Las operaciones del servidor se implementan en src/bixie_matator/web_dashboard.py y en los módulos de comandos correspondientes.

## Seguridad y límites

- La autorización se vuelve a comprobar en el backend para cada servidor y operación.
- Las acciones de canales requieren los permisos apropiados de administración de canales; las acciones de roles requieren gestión de roles.
- Los IDs de roles, canales y miembros se validan dentro del servidor seleccionado. Un ID de otro servidor se rechaza.
- Las acciones destructivas requieren confirmación del usuario en la interfaz.
- Las cargas de archivo tienen límites de tamaño, tipo y cantidad.
- La importación desde Discord muestra una vista previa antes de confirmar; no copia miembros, mensajes, hilos ni todos los permisos de canal.
- El dashboard Matator no reutiliza sesiones OAuth, IDs internos o almacenamiento del dashboard Discord.

## Persistencia

Las sesiones OAuth del dashboard se guardan cifradas en el directorio .state configurado por el proceso principal Bixie. La clave local y los archivos de sesión se crean con permisos restringidos. Los cambios de configuración se almacenan en el estado de Matator por servidor.

El checkout del repositorio y el directorio de estado persistente deben permanecer separados. Actualizar el código de Matator no debe eliminar las configuraciones ni las sesiones persistentes.

## Solución de problemas

- **No aparece un servidor:** comprueba que la cuenta sea propietaria o tenga permisos administrativos admitidos y vuelve a iniciar sesión.
- **No se puede cambiar de servidor:** comprueba que el usuario siga teniendo permisos en el servidor de destino.
- **Un canal o rol no aparece:** actualiza la página para volver a leer el snapshot y confirma que el bot tiene acceso al recurso.
- **Una operación devuelve permiso denegado:** revisa permisos y jerarquía del bot en Matator.
- **El panel no carga:** comprueba el proceso Matator, el dashboard local 127.0.0.1:10001, el flujo OAuth y el dominio público.
- **Los cambios desaparecen tras una actualización:** revisa MATATOR_HOME y BIXIE_MATATOR_STATE_HOME; no deben apuntar al checkout temporal de código.

## Referencias

- [Comandos Matator](COMMANDS.md)
- [Interacciones y componentes](MATATOR_INTERACTIONS.md)
- [Ejemplos](EXAMPLES.md)
- [Bixie Bridge para Matator](BIXIE_BRIDGE.md)
