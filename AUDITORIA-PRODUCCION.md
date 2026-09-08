# Auditoría de Minecraft Multiversion

> Auditor?a inicial conservada como historial. Las correcciones posteriores y su estado est?n en [CAMBIOS-P1.md](CAMBIOS-P1.md).

Fecha: 2026-09-08. Revisión del código local; entrypoint 1.4.0.

**Dictamen: no aprobar todavía el despliegue general.** Hay una base funcional y pruebas útiles, pero faltan garantías de recuperación ante instalaciones fallidas y pruebas reales de las imágenes. Incorporar un antivirus no resuelve esos problemas.

## Alcance y evidencia

Revisados el egg, instalador, arranque, workflows, Dockerfiles y pruebas; también los puntos de integración de Hex Minecraft Versions, su control de operaciones y el protocolo de Modpacks en el proyecto vecino. No es una auditoría completa de todos los controladores Blueprint ni del nodo de producción.

Pruebas ejecutadas en Windows con Node y Git Bash:

| Comprobación | Resultado |
|---|---|
| `node tests/static.mjs` | Correcta: instalador embebido, estados JSON, ocho imágenes y estructura del release |
| `bash -n images/entrypoint.sh` y `bash -n install.sh` | Sintaxis Bash correcta; no sustituye ejecutar el instalador en Alpine/ash |
| `bash tests/args-jar.sh` | 11 comprobaciones correctas |
| `bash tests/requests.sh` | 5 escenarios correctos |
| `herramientas/check-minecraft-contract.js` del proyecto Blueprint | Contrato correcto: 26 valores, Java y exclusiones |
| `hexminecraftversion/tests/regression.mjs` | Regresiones estáticas correctas |
| `Minecraft/tests/ecosystem-regression.mjs` | Regresiones estáticas correctas |
| `bash tests/mcjars.sh` | **Omitida por falta de jq real**; el script sale con código 0 incluso al omitirla |

No se ejecutaron Docker, PHP/Laravel, ShellCheck, servidores Minecraft, escáner ni pruebas contra Panel/Wings. No se descargó ni ejecutó malware. No se modificaron scripts, egg o módulos: este archivo documenta la auditoría y la propuesta de implementación.

## Hallazgos prioritarios

Las referencias indican el código revisado y pueden cambiar tras futuras modificaciones. P1 debe resolverse antes del lanzamiento general; P2 antes de anunciar la función afectada como validada.

### P1 — Instalaciones sin recuperación transaccional

**Evidencia:** `install.sh:140` inicia la limpieza antes de resolver y descargar artefactos; `MinecraftVersionsServer.php:305` detiene, limpia y después ejecuta descargas. No hay staging ni restauración del runtime anterior en esos flujos.

Una caída de red, checksum incorrecto, disco lleno o receta incompatible deja archivos eliminados y el servidor sin poder arrancar. `WIPE_ON_INSTALL=1` es el valor predeterminado y alcanza mundos y plugins. Con `SERVER_SOFTWARE=none` sin solicitud nueva, el instalador también puede limpiar y terminar sin descargar nada: el retorno para `none` está después del borrado.

**Corrección propuesta:** validar la operación completa antes de tocar datos; preparar descargas en un directorio temporal aislado; verificar artefactos y espacio; detener y confirmar offline; respaldar runtime/estado y hacer el reemplazo; registrar el éxito al final. El modo wipe requiere respaldo recuperable o una política explícita de pérdida de datos. Debe existir una prueba de restauración, no solo de creación del backup.

### P1 — La recuperación por Reinstalar no coincide con el comentario del módulo

**Evidencia:** `MinecraftVersionsServer.php:336` aplica variables después de descargar. El `catch` alrededor de la línea 350 afirma que quedan apuntando a lo intentado para repararlo con Reinstalar.

Si falla una descarga antes de `applyVariables`, siguen las variables anteriores aunque ya se eliminó el runtime anterior. Reinstalar puede recuperar una plataforma/build distinta de la seleccionada. Es un fallo deducible del orden de las llamadas, no reproducido con Wings.

**Corrección propuesta:** guardar una operación pendiente separada del estado instalado, con build objetivo y estado de recuperación. Conservar el último estado confirmado hasta completar el reemplazo.

### P1 — Ejecutor mcjars incompleto y validación insuficiente

**Evidencia:** `install.sh:1196` (`mcjars_safe_path`) solo rechaza vacío, ruta absoluta y `..`; el ejecutor alrededor de la línea 1244 admite download/unzip/remove y omite tipos desconocidos. El final omite la validación del artefacto cuando `MCJARS_INSTALLED=1`. `MinecraftVersionsServer.php:610` también omite tipos desconocidos en `runStep`.

Una receta nueva puede quedar parcialmente aplicada y terminar declarada correcta. La validación léxica del egg no impide atravesar un enlace simbólico preexistente; no comprueba el contenido del ZIP ni restringe el esquema de URL. No se ha demostrado una fuga del contenedor: el riesgo depende de receta, archivos previos y permisos del instalador.

**Corrección propuesta:** validar todos los pasos antes de ejecutar, rechazar tipos desconocidos, usar HTTPS y controlar redirecciones/destinos, comprobar rutas resueltas y enlaces, extraer en staging con límites y verificar un runtime arrancable antes de publicar estados. No usar la misma validación para una ubicación de extracción y una ruta de borrado. Añadir fixtures offline de recetas válidas, desconocidas, truncadas y maliciosas.

### P1 — Las imágenes llamadas inmutables siguen dependiendo de tags reutilizables

**Evidencia:** `.github/workflows/build-images.yml:56` genera fecha + siete caracteres del commit. Dos ejecuciones del mismo commit el mismo día producen la misma referencia. El manifiesto registra digests, pero el egg generado usa tags. Además, el egg conserva el namespace del JSON local mientras el build publica en el del propietario de GitHub.

**Corrección propuesta:** incorporar `run_id` y `run_attempt`, generar todas las referencias desde la imagen efectivamente publicada y fijar el artefacto por digest cuando Panel/Wings y el resolutor de Java lo admitan. Probar esa compatibilidad antes de cambiar el formato. El resumen debe salir del mismo objeto que el egg para evitar discrepancias.

### P1 — El nonce local no es una frontera de seguridad

**Evidencia:** `install.sh:93` decide si consumió una solicitud leyendo archivos dentro del volumen del cliente. El README reconoce que el denylist no cubre el borrado por Wings. Un proceso Java del cliente también puede modificar archivos del volumen sin pasar por el denylist.

Si desaparecen ambos registros y sigue presente la variable de solicitud, una reinstalación puede repetirla, incluido su modo wipe. Base64 y un nonce no son una firma criptográfica, aunque la descripción del egg use la palabra «firmado».

**Corrección propuesta:** registrar el consumo en el panel, limpiar la solicitud tras confirmar la operación y vincularla a servidor, operación y expiración. Un archivo local puede servir como pista de recuperación, pero no como autoridad de autorización. Verificar también reintentos tras caída del instalador.

### P2 — Presupuesto de memoria sin margen por defecto

**Evidencia:** `images/entrypoint.sh:1478`, `LOWER_XMX=0` y `-Xmx${SERVER_MEMORY}M`.

El heap puede alcanzar toda la asignación, dejando fuera metaspace, buffers directos, stacks y memoria nativa. Añadir un escáner en el mismo contenedor aumenta el riesgo si se solapan procesos. No se midió un OOM en este entorno.

**Corrección propuesta:** probar una reserva por plan, por ejemplo partir de 80% y ajustarla con carga real. Validar Xms, límites pequeños y memoria ilimitada. Finalizar el escáner y sus hijos antes de arrancar Minecraft. [Docker: límites de recursos](https://docs.docker.com/engine/containers/resource_constraints/).

### P2 — Flags por versión de Java, sin distinguir implementación

**Evidencia:** `build_gc_flags`, alrededor de `images/entrypoint.sh:1503`, usa Aikar/G1 también en imágenes OpenJ9; Shenandoah se agrega sin comprobar disponibilidad. No existe detección de la VM.

No debe afirmarse que Aikar quedó aplicado en OpenJ9: esa VM puede ignorar opciones `-XX` desconocidas. **No se afirma que todas esas opciones impidan el arranque.** Separar perfiles HotSpot/OpenJ9 y validar opciones con cada imagen. [Documentación OpenJ9](https://eclipse.dev/openj9/docs/xxignoreunrecognizedxxcolonoptions/).

### P2 — Cobertura de CI menor que la funcionalidad anunciada

**Evidencia:** `lint-egg.yml` no se dispara por cambios exclusivos de `images/**` o `tests/**`; los workflows no ejecutan los bancos locales revisados. `tests/bin/jq` acepta cualquier validación `-e`, y `tests/mcjars.sh` puede informar éxito de proceso sin haber probado nada.

**Corrección propuesta:** ejecutar regresiones offline en cada PR pertinente; probar validación con jq real; distinguir skip de pass; separar pruebas de API de pruebas deterministas. Agregar smoke tests de todas las imágenes, apagado por señal, primer arranque, actualización fallida y cambio de loader.

### P2 — Reproducción exacta de build no garantizada al fallar mcjars

**Evidencia:** `install.sh:1315` permite pasar al instalador propio cuando falla la build guardada. En `install_mcjars_build` no se actualiza `VERSION` desde la build resuelta; además lee `.version.java` aunque la consulta limita campos de build.

El fallback favorece disponibilidad, pero puede instalar otra build y conservar metadatos imprecisos. **Propuesta:** un modo estricto para reinstalar la build exacta; si no está disponible, detener con una explicación. Probar el contrato real de la API y escribir versión/Java desde la respuesta confirmada. La falta de metadatos Java queda pendiente de verificar contra la API.

## Propuesta de MCAntiMalware

Es una opción pertinente para detectar plugins maliciosos de Minecraft. Es un ejecutable Java, no un plugin; su README exige Java 17+. No debe presentarse como garantía de ausencia de malware ni como detector universal de minadores nativos. [Repositorio oficial](https://github.com/OpticFusion1/MCAntiMalware).

### Integración recomendada

1. Ejecutar el análisis con el servidor apagado, después de actualizar/instalar complementos —incluido `install_geyser`— y antes del `exec` de Minecraft.
2. Para la primera versión, usar un servicio aislado administrado por el nodo, con Java 17/21 dedicado. Así también cubre servidores Java 8, 11 y 16 sin sustituir su Java. No introducir Java moderno en el PATH del juego.
3. Fijar versión y SHA-256 del escáner; actualizar motor y firmas mediante una tarea administrada, con última versión válida y despliegue canario. No descargar `latest` en cada arranque.
4. Analizar una instantánea de los artefactos ejecutables pertinentes, sin seguir enlaces fuera del servidor y con límites de tamaño, descompresión, CPU, RAM y tiempo. Incluir las rutas de actualización de plugins que vaya a consumir el runtime. Ampliar a mods/JAR principal solo tras medir cobertura y falsos positivos.
5. Mantener motor, política, resultados y caché fuera del volumen modificable por el cliente. Cachear por SHA-256 del archivo + versión del motor + revisión de firmas; nunca solo por nombre o fecha.
6. Publicar en Blueprint estados separados: sin detecciones, detectado, fallido e incompleto. Registrar archivo, hash, regla, duración y versión de firmas. Una excepción administrativa debe quedar limitada a un hash y auditada.
7. Comenzar en canario con modo informativo. Tras calibrar, bloquear detecciones confirmadas. No borrar automáticamente archivos; preservar evidencia y ofrecer sustitución/restauración controlada.

La política ante timeout debe ser explícita: en modo obligatorio, un análisis fallido/incompleto impide arrancar con un motivo recuperable; en modo informativo permite continuar mostrando que **no se pudo validar**. No mostrar «limpio» cuando falla la herramienta.

### Condición previa al desarrollo del adaptador

La wiki enumera `singleScan`, `scanDirectory` y controles de actualización, pero es antigua y remite a `--help` del JAR. El código consultado en `master` usa colas de trabajo y registra excepciones: no aporta por sí solo un contrato verificado de códigos de salida para integrar un bloqueo. No conectar simplemente `java -jar ... && java -jar server.jar` ni decidir por un grep de «virus». [Wiki CLI](https://github.com/OpticFusion1/MCAntiMalware/wiki/Command-Line-Arguments), [Scanner.java](https://github.com/OpticFusion1/MCAntiMalware/blob/master/MCAntiMalware-Core/src/main/java/optic_fusion1/antimalware/scanner/Scanner.java).

Seleccionar una release concreta y probar que espera a terminar todos los archivos, distingue errores y detecciones y permite generar un resultado estructurado. Si no lo ofrece, hace falta adaptar el motor o su interfaz de resultados. La integración propuesta **no está implementada ni validada** en esta auditoría.

Un análisis previo reduce instalaciones accidentales, pero no impide que un plugin descargue código después ni que alguien cambie archivos tras el escaneo. Para un bloqueo resistente se necesita controlar mutaciones entre análisis y arranque desde el nodo; un módulo de interfaz por sí solo no intercepta SFTP, consola y todas las vías de inicio.

## Mejoras adicionales con utilidad operativa

| Prioridad | Mejora | Beneficio y ubicación |
|---|---|---|
| Alta | Backup/restauración antes de cambiar loader o versión | Evita pérdida de mundos; coordinar desde Blueprint y almacenamiento de backups |
| Alta | Instalación transaccional e historial de operación | Recupera fallos de API/disco y muestra qué build quedó confirmada |
| Alta | Límites de CPU, memoria y procesos; vigilancia de consumo sostenido | Reduce impacto de mineros, con política en Wings/nodo; CPU alta por sí sola no demuestra malware |
| Media | Inventario de plugins por hash y avisos de cambios | Permite identificar qué se agregó antes de un incidente |
| Media | Diagnóstico de espacio libre, JAR corrupto y Java incompatible | Mensajes claros antes de arrancar, sin cambiar automáticamente versiones mayores |
| Media | Diagnóstico de rendimiento con spark | Integrar acción de soporte cuando sea compatible; Paper lo incluye desde 1.21, evitar instalar un duplicado |
| Media | Escaneo de vulnerabilidades de imágenes y SBOM | Detecta dependencias vulnerables del sistema; complementa el análisis de plugins |

El aislamiento y los límites deben gestionarse desde el nodo. Evitar contenedores privilegiados y acceso del juego al socket Docker; revisar montajes y conectividad entre clientes. [Docker: seguridad](https://docs.docker.com/engine/security/). Para el diagnóstico de rendimiento, consultar [Paper: profiling](https://docs.papermc.io/paper/profiling/).

## Criterios de salida a producción

- Resolver P1 y comprobar recuperación tras descarga fallida, hash incorrecto, disco lleno y caída durante el reemplazo.
- Probar creación/reinstalación/preserve/wipe y cambios Paper ↔ Forge/NeoForge/Fabric, híbridos y proxies en un Panel/Wings de staging.
- Probar cada imagen publicada en sus arquitecturas declaradas, con las flags finales y sus versiones de Minecraft compatibles.
- Verificar parada, reinicio, estado ready y ausencia de procesos huérfanos.
- Validar seguridad del escáner con fixtures inertes o casos oficiales controlados, falsos positivos, timeout, firmas no disponibles y modificación de archivos durante la operación.
- Medir tiempo de arranque p50/p95 y consumo de recursos con conjuntos representativos de plugins/modpacks; fijar límites a partir de esos datos.
- Validar que el artefacto descargado del CI corresponde exactamente a los digests publicados y ensayar rollback.

La siguiente implementación debería empezar por recuperación de instalaciones y publicación reproducible, seguida de pruebas de imágenes; después, incorporar el análisis antimalware en canario.
