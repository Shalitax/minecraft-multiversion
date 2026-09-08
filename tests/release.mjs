import assert from 'node:assert/strict';
import fs from 'node:fs';
import { productionEgg } from '../build-release.mjs';

const egg = JSON.parse(fs.readFileSync(new URL('../egg-minecraft-multiversion.json', import.meta.url)));
const tags = ['25', '21', '17', '17j9', '16', '11', '8', '8j9'];
const manifest = {
    version: '20260908-abcdef0-123-2', built_at: '2026-09-08T00:00:00Z',
    images: tags.map(java => {
        const reference = `ghcr.io/another-owner/minecraft-multiversion:java_${java}-20260908-abcdef0-123-2`;
        const digest = 'sha256:' + 'a'.repeat(64);
        return { java, reference, digest, pinned: `${reference}@${digest}` };
    }),
};
const result = productionEgg(egg, manifest);
assert.deepEqual(Object.keys(result.docker_images), Object.keys(egg.docker_images));
assert.deepEqual(result.variables, egg.variables);
for (const [label, image] of Object.entries(result.docker_images)) {
    assert.match(image, /^ghcr.io\/another-owner\//);
    assert.match(image, /@sha256:[a-f0-9]{64}$/);
    // Same matching rule as MinecraftJavaResolver: labels and Java tags remain.
    const java = label.match(/Java (\d+)/)[1];
    assert.match(`${label} ${image}`, new RegExp(`java[ _:\\-]*${java}(?!\\d)`, 'i'));
}
assert.throws(() => productionEgg(egg, { ...manifest, images: manifest.images.slice(1) }));
assert.throws(() => productionEgg(egg, { ...manifest, images: [...manifest.images, manifest.images[0]] }));
assert.throws(() => productionEgg(egg, { ...manifest, version: 'wrong-build' }));
assert.throws(() => productionEgg(egg, { ...manifest, images: manifest.images.map(i => ({ ...i, digest: 'bad' })) }));
console.log('OK: release por digest, registry real, ocho imagenes y contrato de etiquetas.');
