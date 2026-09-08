import fs from 'node:fs';
import { pathToFileURL } from 'node:url';

// Use only references whose digests were resolved from this build's registry.
export function productionEgg(source, manifest) {
    const egg = structuredClone(source);
    const entries = new Map();
    for (const item of manifest.images ?? []) {
        if (entries.has(item.java) || !/^sha256:[a-f0-9]{64}$/.test(item.digest)) {
            throw new Error('Digest invalido o imagen duplicada en el manifiesto.');
        }
        if (!item.reference.endsWith(`:java_${item.java}-${manifest.version}`)
            || item.pinned !== `${item.reference}@${item.digest}`) {
            throw new Error('Referencia del manifiesto incoherente.');
        }
        entries.set(item.java, item);
    }
    const used = new Set();
    for (const [label, image] of Object.entries(egg.docker_images)) {
        const java = /:java_(8j9|17j9|8|11|16|17|21|25)$/.exec(image)?.[1];
        if (!java || !entries.has(java) || used.has(java)) {
            throw new Error(`Falta imagen publicada para ${label}.`);
        }
        egg.docker_images[label] = entries.get(java).pinned;
        used.add(java);
    }
    if (used.size !== 8 || entries.size !== 8) throw new Error('El release requiere las ocho imagenes.');
    egg.exported_at = manifest.built_at;
    return egg;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    const source = JSON.parse(fs.readFileSync('egg-minecraft-multiversion.json', 'utf8'));
    const manifest = JSON.parse(fs.readFileSync('dist/images-manifest.json', 'utf8'));
    fs.writeFileSync('dist/egg-minecraft-multiversion.json', JSON.stringify(productionEgg(source, manifest), null, 4) + '\n');
}
