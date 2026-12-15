# Guía de pruebas — Minecraft Multiversion

Comprobaciones para validar cambios en el egg antes de publicarlos. Los mismos
controles corren en `.github/workflows/lint-egg.yml` y
`.github/workflows/build-images.yml`.

## Requisitos locales

- `bash`, `sh` y `python3`
- `node` (obligatorio para `sync-egg.sh`, `set-registry.sh` y
  `build-release.mjs`)
- Opcional: `shellcheck`, `curl` y `jq` para las pruebas contra APIs reales
- Docker solo hace falta para construir imágenes locales; no es necesario para
  validar scripts

## 1. Sintaxis

```bash
bash -n images/entrypoint.sh
bash -n images/build.sh
bash -n sync-egg.sh
bash -n set-registry.sh
sh -n install.sh
bash -n install.sh
```

`install.sh` corre con `ash` de Alpine; `sh -n` es la comprobación principal.

## 2. Instalador embebido sincronizado

```bash
./sync-egg.sh --check
```

Falla si `install.sh` o `installer-support.py` cambiaron y el script del JSON no
se regeneró, o si el script comprimido supera los 65 535 bytes que admite la
columna del panel. Después de cambiar `install.sh` o `installer-support.py`:

```bash
./sync-egg.sh
```

Esto actualiza `egg-minecraft-multiversion.json`; hay que volver a importarlo en
producción. `sync-egg.sh` necesita `node`.

## 3. Estructura del egg

El CI valida `meta.version = PTDL_v2`, que `docker_images` no esté vacío y use
minúsculas, que no haya variables duplicadas, que cada variable tenga `rules`,
que los `default_value` pasen sus reglas `in:` y `regex:`, y que el denylist no
proteja los marcadores que escribe el módulo de versiones. Se puede reproducir
con `node` usando el bloque del paso **Validate egg JSON and defaults** de
`.github/workflows/lint-egg.yml`.

Puntos clave del denylist:

- No deben estar protegidos `.multiversion-software`, `.multiversion-version` ni
  `.hexminecraftversion-installed.json`: los escribe el módulo de versiones por
  la API de archivos de Wings y protegerlos rompe sus instalaciones.
- Sí debe estar protegido `.multiversion-consumed-nonce`.

## 4. ShellCheck

```bash
shellcheck -S error images/entrypoint.sh install.sh sync-egg.sh set-registry.sh
```

Para revisar avisos además de errores:

```bash
shellcheck -S warning images/entrypoint.sh install.sh images/build.sh sync-egg.sh set-registry.sh
```

## 5. Pruebas funcionales recomendadas

No están automatizadas en el CI, pero conviene ejecutarlas al tocar estas áreas:

### Detección de software y comando de arranque

Extraer las funciones de `images/entrypoint.sh` (todo antes de la sección
`Main`) en un directorio temporal y probar:

- `quilt-server-launch.jar` y `fabric-server-launch.jar` arrancan con
  `-jar <lanzador>`, no con `server.jar`.
- Un `server.jar` de Fabric (manifiesto con `net.fabricmc.installer.ServerLauncher`)
  se detecta como `fabric`.
- Forge/NeoForge 1.17+ usan `@unix_args.txt`; Forge 26.x con `-jar shim.jar`
  dentro de los args sigue pasando por `ensure_args_jar`.
- Un `-Xms` mayor que `-Xmx` se limita con aviso en vez de romper el arranque.
- En OpenJ9 (`IS_OPENJ9=1`) no se añaden flags de Aikar/G1, ZGC, Shenandoah ni
  SIMD.
- Velocity 4.x con Java menor que 25 muestra aviso en `validate`.
- Waterfall muestra el aviso de descontinuado usando `.multiversion-software`.

### `optimize_configs`

Con `yq` real o un stub que registre las llamadas:

- Un servidor Paper 26.4 con `config/paper-world-defaults.yml` y sin
  `bukkit.yml`/`spigot.yml` aplica el preset y escribe las claves fusionadas
  (`entities.spawning.spawn-limits.*`, `entities.activation-range.*`,
  `entities.behavior.merge-radius.*`, `collisions.max-entity-collisions`).
- Un servidor Paper nuevo antes del primer arranque no se marca como «sin
  configs de Bukkit»: espera al segundo arranque.
- Un servidor con `.multiversion-optimized` en `1` y `bukkit.yml`/`spigot.yml`
  existentes no se sobrescribe.
- Un servidor Paper 26.4 marcado por error con `1` y sin `bukkit.yml`/`spigot.yml`
  se re-evalúa y pasa a preset `2`.

### Instaladores

Comprobar contra las APIs reales (o al menos que respondan y tengan el formato
esperado):

```bash
UA='pterodactyl-mc-multiversion/1.0 (+https://hexservers.com)'

# Fill v3 (PaperMC y Leaf)
curl -fsSL -A "$UA" https://fill.papermc.io/v3/projects/paper | jq '.versions | keys[0:5]'
curl -fsSL -A "$UA" https://dl.leafmc.one/v3/projects/leaf | jq '.versions | keys[0:5]'

# Forge / NeoForge
curl -fsSL -A "$UA" https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json | jq '.promos | to_entries | map(select(.key | endswith("-latest"))) | last'
curl -fsSL -A "$UA" https://maven.neoforged.net/releases/net/neoforged/neoforge/maven-metadata.xml | grep -o '<version>[^<]*' | tail -5

# Mohist (API nueva)
curl -fsSL -A "$UA" https://api.mohistmc.com/project/mohist/versions | jq '.[].name'
curl -fsSL -A "$UA" https://api.mohistmc.com/project/mohist/1.20.1/builds/latest | jq '{id, file_sha256}'

# BungeeCord (GitHub Releases)
curl -fsSL -A "$UA" https://api.github.com/repos/SpigotMC/BungeeCord/releases/latest | jq '{tag_name, assets: [.assets[].name]}'

# Búsqueda de versión de Minecraft en modpacks (26.x incluido)
# Probar con directorios falsos que contengan:
#   libraries/net/neoforged/neoforge/26.4.0.34-beta
#   libraries/net/minecraftforge/forge/26.4-67.0.5
#   versions/26.4/26.4.json
#   minecraft_server.26.4.jar
# y confirmar que detect_modpack_minecraft_version devuelve 26.4 / 26.1.2 / 1.21.1 según corresponda.
```

`installer-support.py` se puede probar directamente con `python3`:

```bash
python3 installer-support.py path /tmp/stage server.jar
python3 installer-support.py recipe /tmp/stage <<'JSON'
{"build":{"installation":[[{"type":"download","url":"https://example.com/a.jar","file":"server.jar"}]]}}
JSON
```

## 6. Compatibilidad con módulos dependientes

Antes de publicar cambios, verificar que se mantienen estos contratos:

- Variables internas: `HEXMINECRAFTMODPACK_PROTOCOL=2`,
  `HEXMINECRAFTMODPACK_REQUEST`, `HEXMINECRAFTVERSION_PROTOCOL=1`,
  `HEXMINECRAFTVERSION_BUILD`.
- Marcadores en `/mnt/server`: `.multiversion-software`,
  `.multiversion-version`, `.multiversion-consumed-nonce`,
  `.multiversion-update`, `.multiversion-optimized`,
  `.hexminecraftversion-installed.json`,
  `.hexminecraftmodpacks-installed.json`.
- `.hexminecraftversion-installed.json` incluye `java` cuando el instalador
  conoce el requisito del runtime (por ejemplo Velocity 4.4.1 → 25, Paper 26.4
  → 25, Spigot 1.20.4 → 17, BungeeCord → 17). Hex Minecraft Versions lo lee antes
  de deducir la imagen del número de versión.
- El aviso de Waterfall no cambia `.multiversion-software` (sigue siendo
  `waterfall`), `SERVER_SOFTWARE`, la detección ni el arranque.
- `file_denylist` sin los tres marcadores que escribe el módulo de versiones y
  con `.multiversion-consumed-nonce` protegido.
- `docker_images`: las 8 etiquetas (`Java 25`, `Java 21`, `Java 17`,
  `Java 17 (OpenJ9)`, `Java 16`, `Java 11`, `Java 8`, `Java 8 (OpenJ9)`) y el
  formato que espera `build-release.mjs`.
- `SERVER_VERSION` acepta `latest`, `snapshot`, `modpack`, versiones `1.x`/`26.x`,
  versiones con sufijo como `26.4.1-rc-3` y versiones de NeoForge como
  `26.4.0.34-beta`.
- `SERVER_JARFILE` acepta nombres como `server.jar`, `paper.jar`,
  `mi-servidor_1.0.jar`.
- Los mensajes de consola clave que usan los módulos para logs deben seguir
  apareciendo con el mismo formato (`Software detectado: ...`, `Multiversion
  vX.Y.Z | imagen ...`).
- Si se cambia `images/entrypoint.sh`, hay que reconstruir las imágenes; si solo
  cambia `install.sh`/`installer-support.py`, basta con `sync-egg.sh` e importar
  el JSON actualizado.

## 7. Publicación

1. Ejecutar las comprobaciones de arriba.
2. Subir los cambios a `main` (dispara `build-images.yml` si cambia `images/**`).
3. Descargar el artefacto de producción (`egg-minecraft-multiversion.json` con
   tags fijados por digest e `images-manifest.json`).
4. Importar ese egg en el panel y probar en un servidor canario antes de
   extenderlo.
