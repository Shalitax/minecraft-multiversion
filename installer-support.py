"""Installer support, embedded by sync-egg.sh. Python is install-only.

The journal provides crash recovery, not authorization against volume owners.
No server process may run while a transaction is present.
"""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from urllib.parse import urlsplit
import zipfile

TRANSACTION = '.multiversion-install'


def sync_dir(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def save(tx, state):
    target = tx / 'journal.json'
    with (tx / 'journal.next').open('w', encoding='utf8') as output:
        json.dump(state, output)
        output.flush()
        os.fsync(output.fileno())
    os.replace(tx / 'journal.next', target)
    sync_dir(tx)


def remove(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def materialize_file_links(root):
    # Installers may create unix_args.txt as an alias into libraries. Convert
    # internal file aliases to real files before moving staging to the live root.
    # Validate the entire list first; never follow directory links or read outside.
    boundary = root.resolve(strict=True)
    links = []
    for base, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(base) / name
            if not path.is_symlink():
                continue
            try:
                target = path.resolve(strict=True)
                target.relative_to(boundary)
            except (OSError, RuntimeError, ValueError) as error:
                raise ValueError('Enlace no permitido en la instalacion: ' + str(path)) from error
            if not target.is_file():
                raise ValueError('Solo se permiten enlaces internos a archivos: ' + str(path))
            links.append((path, target))
    for path, target in links:
        fd, temporary = tempfile.mkstemp(prefix='.multiversion-link-', dir=path.parent)
        os.close(fd)
        try:
            shutil.copy2(target, temporary)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def tree_safe(root):
    # Copying links could let a third-party installer overwrite the live tree.
    for base, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(base) / name
            mode = path.lstat().st_mode
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise ValueError('Enlace o archivo especial no permitido: ' + str(path))


def journal(root):
    tx = root / TRANSACTION
    if tx.is_symlink() or not tx.is_dir():
        raise ValueError('Error interno de instalacion (recuperacion 1). Contacta con soporte.')
    for name in ('journal.json', 'previous', 'staged'):
        if (tx / name).is_symlink():
            raise ValueError('Error interno de instalacion (recuperacion 2). Contacta con soporte.')
    state = json.loads((tx / 'journal.json').read_text(encoding='utf8'))
    if state.get('phase') not in {'preparing', 'moving_old', 'installing', 'removing_new', 'restoring', 'committed'}:
        raise ValueError('Error interno de instalacion (recuperacion 3). Contacta con soporte.')
    for key in ('old', 'new'):
        if not isinstance(state.get(key), list) or any(
            not isinstance(n, str) or n in {'', '.', '..', TRANSACTION}
            or '/' in n or '\\' in n or '\x00' in n for n in state[key]
        ):
            raise ValueError('Error interno de instalacion (recuperacion 4). Contacta con soporte.')
    return tx, state


def move(source, destination):
    os.replace(source, destination)
    sync_dir(source.parent)
    sync_dir(destination.parent)


def recover(root):
    tx = root / TRANSACTION
    if not os.path.lexists(tx):
        return
    tx, state = journal(root)
    if state['phase'] in {'installing', 'removing_new'}:
        state['phase'] = 'removing_new'
        save(tx, state)
        for name in state['new']:
            remove(root / name)
        sync_dir(root)
        state['phase'] = 'restoring'
        save(tx, state)
    if state['phase'] in {'moving_old', 'restoring'}:
        for name in state['old']:
            previous = tx / 'previous' / name
            # lexists: a broken link from the old tree must be restored too.
            if os.path.lexists(previous):
                move(previous, root / name)
    # Rename completed journal away atomically before recursive cleanup. A
    # cleanup failure must not turn a valid live tree into a broken journal.
    trash = root / '.multiversion-install-cleanup'
    if os.path.lexists(trash):
        raise ValueError('Error interno de instalacion (limpieza 1). Contacta con soporte.')
    move(tx, trash)
    remove(trash)
    sync_dir(root)


def inventory(root):
    result = {}
    for base, dirs, files in os.walk(root, followlinks=False):
        if Path(base) == root:
            dirs[:] = [name for name in dirs if name != TRANSACTION]
        for name in dirs + files:
            path = Path(base) / name
            info = path.lstat()
            # Live links are fingerprinted, renamed and restored; never followed.
            if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                raise ValueError('Archivo activo especial no permitido: ' + str(path))
            result[path.relative_to(root).as_posix()] = [info.st_size, info.st_mtime_ns,
                                                       info.st_ctime_ns, info.st_mode, info.st_ino]
    return result


def copy_live_entry(boundary, path, target):
    mode = path.lstat().st_mode
    if stat.S_ISDIR(mode):
        target.mkdir()
    elif stat.S_ISREG(mode):
        shutil.copy2(path, target)
    elif stat.S_ISLNK(mode):
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(boundary)
        except (OSError, RuntimeError, ValueError) as error:
            raise ValueError('Enlace roto, circular o externo en el servidor: ' + str(path)) from error
        if not resolved.is_file():
            raise ValueError('Solo se conservan enlaces internos a archivos: ' + str(path))
        shutil.copy2(resolved, target)
    else:
        raise ValueError('Archivo especial no permitido: ' + str(path))


def copy_live(root, source, destination):
    # Older installs could leave unix_args.txt as a link into libraries. Keep
    # internal file links as real files; never copy a link or follow one out.
    boundary = root.resolve(strict=True)
    copy_live_entry(boundary, source, destination)
    if not stat.S_ISDIR(source.lstat().st_mode):
        return
    for base, dirs, files in os.walk(source, followlinks=False):
        for name in dirs + files:
            path = Path(base) / name
            copy_live_entry(boundary, path, destination / path.relative_to(source))


def prepare(root, preserve):
    recover(root)
    if os.path.lexists(root / '.multiversion-install-cleanup'):
        raise ValueError('Error interno de instalacion (limpieza 2). Contacta con soporte.')
    # Reserve the transaction name; never trust a pre-existing directory.
    tx = root / TRANSACTION
    tx.mkdir(mode=0o700)
    save(tx, {'phase': 'preparing', 'old': [], 'new': []})
    (tx / 'previous').mkdir()
    stage = tx / 'staged'
    stage.mkdir()
    save(tx, {'phase': 'preparing', 'old': [], 'new': [], 'baseline': inventory(root)})
    if preserve:
        for source in root.iterdir():
            if source.name != TRANSACTION:
                copy_live(root, source, stage / source.name)
    return stage


def commit(root):
    tx, state = journal(root)
    if state['phase'] != 'preparing':
        raise ValueError('Error interno de instalacion (preparacion). Contacta con soporte.')
    stage = tx / 'staged'
    # inventory() also rejects special live files. Live links (unix_args.txt
    # from older installs) are only renamed into previous/, never followed.
    if inventory(root) != state.get('baseline'):
        raise ValueError('Los archivos activos cambiaron durante la instalacion; se conserva su estado actual. Reintenta sin operaciones simultaneas.')
    materialize_file_links(stage)
    tree_safe(stage)
    # Flush prepared data before the durable journal can declare it committed.
    for base, dirs, files in os.walk(stage, topdown=False):
        for name in files:
            with (Path(base) / name).open('rb') as prepared:
                if os.name != 'nt':
                    os.fsync(prepared.fileno())
        sync_dir(base)
    # Refuse a pack that would collide with recovery metadata after promotion.
    for name in (TRANSACTION, '.multiversion-install-cleanup'):
        if os.path.lexists(stage / name):
            raise ValueError('El paquete contiene una ruta reservada: ' + name)
    state.update(old=[p.name for p in root.iterdir() if p.name != TRANSACTION],
                 new=[p.name for p in stage.iterdir()], phase='moving_old')
    save(tx, state)
    for name in state['old']:
        move(root / name, tx / 'previous' / name)
    state['phase'] = 'installing'
    save(tx, state)
    for name in state['new']:
        move(stage / name, root / name)
    state['phase'] = 'committed'
    save(tx, state)
    recover(root)


def safe_path(root, name, dot=False):
    if dot and name == '.':
        return root
    if not isinstance(name, str) or not name or name.startswith(('/', '-')) or '\\' in name:
        raise ValueError('Ruta no valida: ' + repr(name))
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError('Caracter de control en ruta.')
    if ':' in name or any(p in {'', '.', '..'} for p in name.split('/')):
        raise ValueError('Ruta no relativa o ambigua: ' + name)
    target = root
    for component in name.split('/'):
        target = target / component
        if target.is_symlink():
            raise ValueError('Enlace no permitido: ' + str(target))
    return target


def safe_url(value):
    if not isinstance(value, str):
        raise ValueError('URL no valida.')
    url = urlsplit(value)
    if url.scheme != 'https' or not url.hostname or url.username or url.password or any(ord(c) < 33 for c in value):
        raise ValueError('La descarga debe usar una URL HTTPS sin credenciales.')


def recipe(root, payload):
    groups = payload.get('build', {}).get('installation')
    if not isinstance(groups, list) or not groups:
        raise ValueError('Los datos de instalacion de esta build estan vacios.')
    steps = []
    for group in groups:
        if not isinstance(group, list) or not group:
            raise ValueError('Grupo de instalacion no valido.')
        for step in group:
            if not isinstance(step, dict):
                raise ValueError('Paso de instalacion no valido.')
            kind = step.get('type')
            if kind == 'download':
                safe_url(step.get('url', ''))
                safe_path(root, step.get('file'))
            elif kind == 'unzip':
                safe_path(root, step.get('file'))
                safe_path(root, step.get('location', '.'), dot=True)
            elif kind == 'remove':
                safe_path(root, step.get('location'))
            else:
                raise ValueError('Tipo de paso no soportado: ' + str(kind))
            steps.append(step)
    if not any(s['type'] == 'download' for s in steps):
        raise ValueError('Los datos de instalacion de esta build no descargan el servidor.')
    return steps


def extract(root, archive, location):
    source = safe_path(root, archive)
    target = safe_path(root, location, dot=True)
    with zipfile.ZipFile(source) as bundle:
        members = bundle.infolist()
        if len(members) > 100000 or sum(m.file_size for m in members) > 20 * 1024**3:
            raise ValueError('ZIP supera el limite de extraccion (100000 entradas / 20 GiB).')
        seen = set()
        for member in members:
            name = member.filename.rstrip('/') if member.is_dir() else member.filename
            if '\\' in member.orig_filename or '\x00' in member.orig_filename:
                raise ValueError('ZIP contiene una ruta ambigua.')
            safe_path(target, name)
            mode = member.external_attr >> 16
            if stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}:
                raise ValueError('ZIP contiene un enlace o archivo especial.')
            if name in seen or member.flag_bits & 1:
                raise ValueError('ZIP duplicado o cifrado.')
            seen.add(name)
        if sum(m.file_size for m in members) > shutil.disk_usage(root).free:
            raise ValueError('Espacio insuficiente para extraer el ZIP.')
        for member in members:
            name = member.filename.rstrip('/') if member.is_dir() else member.filename
            destination = safe_path(target, name)
            if member.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(member) as src, destination.open('wb') as dst:
                    shutil.copyfileobj(src, dst)


def runtime(root, jar):
    materialize_file_links(root)
    tree_safe(root)
    candidates = [safe_path(root, jar), root / 'fabric-server-launch.jar', root / 'quilt-server-launch.jar']
    candidates += [p for p in root.glob('forge-*.jar') if '-installer' not in p.name]
    args = [root / 'unix_args.txt']
    args += list(root.glob('libraries/net/minecraftforge/forge/*/unix_args.txt'))
    args += list(root.glob('libraries/net/neoforged/neoforge/*/unix_args.txt'))
    # Structural verification; successful Java startup is a staging smoke test.
    if any(p.is_file() and p.stat().st_size for p in args):
        return
    for candidate in candidates:
        if candidate.is_file() and zipfile.is_zipfile(candidate):
            with zipfile.ZipFile(candidate) as bundle:
                if 'META-INF/MANIFEST.MF' in bundle.namelist() and bundle.testzip() is None:
                    return
    raise ValueError('La instalacion no dejo un servidor valido; se conservan los archivos anteriores.')


def ricrac(path, arch):
    # Sanity checks for a Ric-Rac modpack installer whose hash is not pinned.
    # They catch corrupt or unrelated downloads, not a compromised ric-rac.org:
    # anyone serving from there can embed these same strings.
    machine = {'x86_64': 0x3E, 'aarch64': 0xB7}.get(arch)
    if machine is None:
        raise ValueError('Arquitectura no soportada: ' + arch)
    data = path.read_bytes()
    if not 1024**2 <= len(data) <= 100 * 1024**2:
        raise ValueError('Tamano inesperado del instalador de modpacks: ' + str(len(data)) + ' bytes.')
    if data[:4] != b'\x7fELF' or data[4] != 2 or data[5] != 1 or int.from_bytes(data[18:20], 'little') != machine:
        raise ValueError('El instalador de modpacks no es un ejecutable Linux de 64 bits para ' + arch + '.')
    identity = re.search(rb'minecraft_modpack_server_installer/[0-9]+\.[0-9]+\.[0-9]+ \(contact@ric-rac\.org\)', data)
    if identity is None:
        raise ValueError('El instalador de modpacks descargado no es el esperado.')
    for option in (b'provider', b'modpack-id', b'modpack-version-id', b'directory'):
        if option not in data:
            raise ValueError('El instalador de modpacks ya no acepta --' + option.decode() + '.')
    print(identity.group(0).decode())


def main():
    action, root_name, *args = sys.argv[1:]
    root = Path(root_name).resolve(strict=True)
    if action == 'recover':
        recover(root)
    elif action == 'prepare':
        print(prepare(root, args[0] == 'preserve'))
    elif action == 'commit':
        commit(root)
    elif action == 'path':
        safe_path(root, args[0])
    elif action == 'recipe':
        for step in recipe(root, json.load(sys.stdin)):
            print(json.dumps(step))
    elif action == 'extract':
        extract(root, *args)
    elif action == 'runtime':
        runtime(root, args[0])
    elif action == 'ricrac':
        ricrac(root, args[0])
    else:
        raise ValueError('Operacion no soportada.')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('ERROR: ' + str(error), file=sys.stderr)
        sys.exit(1)
