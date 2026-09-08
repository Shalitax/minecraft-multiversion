# Correcciones P1 — egg Minecraft Multiversion 1.5.0

Cambios limitados a este proyecto. No se han modificado los módulos Blueprint ni desplegado imágenes o servidores.

## Estado de los hallazgos

| P1 de la auditoría | Resultado |
|---|---|
| Borrado antes de completar instalación | Corregido en el instalador del egg: staging, verificación estructural, promoción y recuperación con diario |
| Recuperación incorrecta de Minecraft Versions | Pendiente del módulo: sus instalaciones directas por Wings no ejecutan el instalador del egg |
| Ejecución incompleta de recetas mcjars | Corregida en el egg: validación completa previa, rechazo de pasos desconocidos, rutas y ZIP controlados, fallo ante build guardada no reproducible |
| Referencias de producción reutilizables o de otro registry | Corregido en el generador: ID de ejecución e intento, registry real del build y referencias fijadas por digest |
| Nonce local como autoridad de seguridad | Mitigación local: conservar el nonce durante reinstalaciones limpias y corregir su descripción. El consumo protegido requiere cambios en el panel |

## Comportamiento de instalación

La instalación se prepara bajo `.multiversion-install/staged`, en el mismo volumen. En modo conservar se copia el árbol actual sin hardlinks y se regenera el runtime en esa copia. Los errores de descarga, validación o falta de espacio no eliminan el árbol activo. El modo modpack conserva mundos/plugins/configuración y reemplaza los mods del pack, como el contrato anterior.

Al confirmar, los archivos anteriores se mueven a `previous`, se publican los preparados y se finaliza el diario. La próxima reinstalación recupera automáticamente una promoción interrumpida antes de leer marcadores y volver a procesar la solicitud. Un arranque con `.multiversion-install` presente se bloquea para no ejecutar un servidor parcialmente sustituido. Un diario inválido se deja para soporte; no se elimina a ciegas.

Se comprueba si cambiaron los metadatos de archivos activos entre preparación y promoción. Si ocurre, se cancela conservando los cambios activos. Es protección contra operaciones simultáneas normales, no un bloqueo distribuido ni una frontera contra modificaciones deliberadas. Durante una reinstalación no deben ejecutarse operaciones de mods/mundos/versiones ni editar archivos por SFTP. La coordinación absoluta con esas vías requiere el panel/nodo.

Con `SERVER_SOFTWARE=none` y sin solicitud nueva no se modifican datos aunque wipe esté activado. Si una build guardada no se puede reproducir, se devuelve un error conservando el servidor anterior; no se instala silenciosamente otra build. Para cambiar deliberadamente de software, el administrador debe actualizar coherentemente software/build o utilizar el módulo.

## Compatibilidad conservada

| Consumidor | Contrato conservado y evidencia |
|---|---|
| Minecraft Modpacks | Protocolo 2, variable Base64 interna, nonce y campos de `.hexminecraftmodpacks-installed.json`. Prueba completa con instalador externo simulado: éxito, fallo, repetición, loader Fabric, conservación de mundos/plugins y sustitución de mods |
| Minecraft Versions | Protocolo 1, build guardada y campos de `.hexminecraftversion-installed.json`. Prueba de reinstalación completa con receta simulada y validación de receta/metadatos contra mcjars real |
| Minecraft Mods | `.multiversion-software`, `.multiversion-version`, loader y rutas de mods. El estado nuevo solo se publica al confirmar la instalación |
| Minecraft Worlds | Mundos estándar y directorios personalizados permanecen idénticos al conservar; una instalación fallida restaura/conserva sus archivos. Wipe exitoso sigue eliminándolos deliberadamente |
| Selección Java | Mismos ocho nombres de imagen y versiones. El egg fuente mantiene tags móviles para el contrato local; el release conserva etiqueta/tag y agrega digest, compatible con la regla revisada de `MinecraftJavaResolver` |

Los marcadores que escriben los módulos siguen fuera del denylist. No se añaden credenciales del panel al contenedor. Las pruebas de contrato y regresiones estáticas del repositorio vecino pasaron.

## Validación realizada

- 25 pruebas Python: recuperación después de cada renombrado de promoción, recuperación interrumpida, disco lleno simulado, mutación concurrente, enlaces, rutas, ZIP, runtime y 11 pruebas del instalador/entrypoint real con transporte simulado y jq real.
- 23 comprobaciones de `tests/mcjars.sh` contra la API real; descarga de NanoLimbo sin ejecutarlo. La prueba ahora devuelve 77 al omitirse por falta de jq o conectividad, en lugar de éxito.
- 11 comprobaciones de `tests/args-jar.sh` y 5 escenarios de `tests/requests.sh`.
- Sincronización de instalador y helper embebidos, sintaxis Bash, contrato de 26 valores y regresiones estáticas del ecosistema Blueprint.
- Pruebas de generación del release: ocho imágenes, rechazo de manifiesto incompleto/duplicado, registry distinto al egg fuente y digest consistente.

CI ejecuta las pruebas offline y añade ejecución en Alpine/ash. Esa ejecución Linux, ShellCheck, el build de imágenes y la prueba integrada en Panel/Wings deben confirmarse en CI/staging: no se ejecutaron Docker ni servidores Minecraft en esta máquina Windows. La sincronización y las pruebas locales no equivalen a certificar el despliegue completo.

## Operación y límites

- Es necesario espacio adicional para copiar los datos conservados y descargar/extractar el runtime. No se elude la cuota de Wings. La falta de espacio durante staging devuelve error conservando los originales.
- Se rechazan enlaces simbólicos y archivos especiales en las rutas procesadas. Revisar serverpacks que los necesiten antes de desplegarlos. Los ZIP mcjars tienen límite de 100000 entradas y 20 GiB expandidos.
- El staging protege frente a fallos del flujo, no a un instalador ejecutable malicioso que acceda expresamente al árbol activo. El instalador externo conserva su verificación SHA-256.
- Las descargas del egg restringen esquema y redirecciones a HTTPS; esto no sustituye restricciones de red del nodo ni constituye protección completa frente a SSRF de una receta de terceros comprometida.
- La comprobación de runtime confirma estructura JAR/args, no sustituye arrancar Minecraft en staging con Java correcto.
- No se conserva un backup permanente después del éxito. La recuperación del diario no sustituye los backups externos ni permite deshacer cambios posteriores en mundos.
- No se implementó MCAntiMalware en esta fase.

## Publicación

1. Versionar los cambios de esta carpeta, incluido `installer-support.py`, `build-release.mjs` y las pruebas.
2. Ejecutar `bash sync-egg.sh --check`; el JSON lleva todo el instalador y el helper, no necesita archivos adicionales en el servidor.
3. Ejecutar el workflow completo de imágenes. Debe producir las ocho variantes con el entrypoint 1.5.0; importar solo el JSON del artefacto generado y conservar `images-manifest.json`.
4. Validar en un servidor canario el pull por digest, selección automática de Java, reinstalación, cambio de loader, modpack, gestión de mods y mundos, y recuperación interrumpida.

Actualizar solo el JSON con las imágenes antiguas no instala el nuevo bloqueo de arranque. Para producción hacen falta el egg y las imágenes del mismo release.
