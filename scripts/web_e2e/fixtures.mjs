/* Deterministic synthetic PHI records. These are integration fixtures, not
 * measured spectra or proof of agreement with a vendor application. */
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { REPO_ROOT } from './config.mjs';

export const FIXTURE_MASSES = [12, 14.003074, 15.994915, 22.989770, 26.981538,
  27.976927, 38.963707, 39.962591, 68.925574, 70.924700];

export function buildRaw({ cycles = 1, size = 16 } = {}) {
  if (!Number.isInteger(cycles) || cycles < 1 || !Number.isInteger(size) || size < 2 || size > 256) {
    throw new Error('Fixture cycles must be positive and raster size must be between 2 and 256');
  }
  const header = Buffer.alloc(20000);
  header.write([
    `Acquire Type=${cycles > 1 ? 'Phased Profile' : 'Spectrum'}`,
    'Polarity=Positive', `Cycles=${cycles}`, `Raster Resolution=${size}`,
    'SystemEx=nanoTOF3+', 'Start Mass (amu)=0.0', 'End Mass (amu)=80.0',
    'MassCalSlopeInUSecPerSqrtAMU=1.0', 'MassCalInterceptInUSec=0.0',
    'Time Resolution (ps)=1.0', 'Ion Species=Bi', 'SputterInterval: 1.0',
    'Field Of View (um)=160', 'Comment=Synthetic deterministic Web integration fixture',
  ].join('\n'), 'ascii');
  const records = [];
  let eventIndex = 0;
  const countsPerCycle = [];
  for (let cycle = 0; cycle < cycles; cycle += 1) {
    let count = 0;
    for (const [massIndex, mass] of FIXTURE_MASSES.entries()) {
      // A symmetric, finite Gaussian profile spanning several spectrum bins.
      // Cycle- and species-dependent amplitude creates distinct depth curves.
      const amplitude = 24 + 3 * massIndex + ((cycle + massIndex) % 4) * 4;
      for (let offset = -10; offset <= 10; offset += 1) {
        const repeats = Math.max(1, Math.round(amplitude * Math.exp(-0.5 * (offset / 2.5) ** 2)));
        const tick = Math.round(Math.sqrt(mass) * 1e6 + offset * 80);
        for (let repeat = 0; repeat < repeats; repeat += 1) {
          const x = eventIndex % size;
          const y = Math.floor(eventIndex / size) % size;
          records.push([((0x20 * 2 ** 26) | tick) >>> 0, x | (y << 11)]);
          eventIndex += 1;
          count += 1;
        }
      }
    }
    countsPerCycle.push(count);
    if (cycles > 1) {
      // PHI depth streaming uses the explicit Length_(s): trailer marker,
      // rather than a generic non-ion status word, to establish cycle edges.
      records.push([0x20 * 2 ** 26, 0x40000000]);
      const marker = Buffer.from('Length_(s):1    ', 'ascii');
      for (let offset = 0; offset < marker.length; offset += 8) {
        records.push([marker.readUInt32LE(offset), marker.readUInt32LE(offset + 4)]);
      }
    }
  }
  const body = Buffer.alloc(records.length * 8);
  records.forEach(([timeWord, pixelWord], index) => {
    body.writeUInt32LE(timeWord, index * 8);
    body.writeUInt32LE(pixelWord, index * 8 + 4);
  });
  return { bytes: Buffer.concat([header, body]), countsPerCycle, masses: [...FIXTURE_MASSES], size };
}

export function writeFixtures(outputDir) {
  const directory = resolve(outputDir);
  mkdirSync(directory, { recursive: true });
  const manifest = { provenance: 'synthetic-integration-fixture', fixtures: {} };
  for (const [name, cycles] of [['surface', 1], ['depth', 6]]) {
    const { bytes, ...evidence } = buildRaw({ cycles });
    // Exercise URL encoding (# and whitespace) when serving report packages.
    const path = join(directory, `synthetic ${name} #1.raw`);
    writeFileSync(path, bytes);
    manifest.fixtures[name] = { path, cycles, ...evidence };
  }
  writeFileSync(join(directory, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`);
  return manifest.fixtures;
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  console.log(JSON.stringify(writeFixtures(process.argv[2] || resolve(REPO_ROOT, '.validation/web_e2e/fixtures')), null, 2));
}
