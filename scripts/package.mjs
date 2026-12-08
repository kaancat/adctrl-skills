// Builds the upload zips for Claude's "Upload a skill": dist/<skill>.zip for every
// plugins/<plugin>/skills/<skill>/ folder, with the folder at the top level of the archive.
// Entries are sorted and dated 1 January 2026, so the same files always give the same bytes.
//
//   node scripts/package.mjs     then attach dist/*.zip to a GitHub release:
//   gh release create v<version> dist/*.zip --title v<version> --notes "..."
//
// The site links https://github.com/kaancat/adctrl-skills/releases/latest/download/<skill>.zip

import { readFile, readdir, writeFile, mkdir } from 'node:fs/promises';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deflateRawSync, crc32 } from 'node:zlib';

const ROOT = fileURLToPath(new URL('../', import.meta.url));
const DOS_TIME = 0; // 00:00:00
const DOS_DATE = ((2026 - 1980) << 9) | (1 << 5) | 1; // 2026-01-01

async function files(dir) {
  const out = [];
  for (const e of (await readdir(dir, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name))) {
    if (e.name === '__pycache__' || e.name === '.DS_Store' || e.name.endsWith('.pyc')) continue;
    if (e.isSymbolicLink()) throw new Error(`refusing a linked file in a skill: ${join(dir, e.name)}`);
    const p = join(dir, e.name);
    if (e.isDirectory()) out.push(...await files(p));
    else out.push(p);
  }
  return out;
}

function zip(entries) {
  const locals = [], centrals = [];
  let offset = 0;
  for (const { name, data } of entries) {
    const nameBuf = Buffer.from(name, 'utf8');
    const packed = deflateRawSync(data, { level: 9 });
    const crc = crc32(data);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0); local.writeUInt16LE(20, 4); local.writeUInt16LE(0x0800, 6);
    local.writeUInt16LE(8, 8); local.writeUInt16LE(DOS_TIME, 10); local.writeUInt16LE(DOS_DATE, 12);
    local.writeUInt32LE(crc, 14); local.writeUInt32LE(packed.length, 18); local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(nameBuf.length, 26); local.writeUInt16LE(0, 28);
    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0); central.writeUInt16LE(0x031e, 4); central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0x0800, 8); central.writeUInt16LE(8, 10); central.writeUInt16LE(DOS_TIME, 12);
    central.writeUInt16LE(DOS_DATE, 14); central.writeUInt32LE(crc, 16); central.writeUInt32LE(packed.length, 20);
    central.writeUInt32LE(data.length, 24); central.writeUInt16LE(nameBuf.length, 28);
    central.writeUInt32LE((0o100644 << 16) >>> 0, 38); central.writeUInt32LE(offset, 42);
    locals.push(local, nameBuf, packed);
    centrals.push(central, nameBuf);
    offset += local.length + nameBuf.length + packed.length;
  }
  const dir = Buffer.concat(centrals);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(entries.length, 8); end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(dir.length, 12); end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, dir, end]);
}

await mkdir(join(ROOT, 'dist'), { recursive: true });
for (const plugin of (await readdir(join(ROOT, 'plugins'))).sort()) {
  const skills = join(ROOT, 'plugins', plugin, 'skills');
  for (const name of (await readdir(skills)).sort()) {
    const folder = join(skills, name);
    const entries = [];
    for (const f of await files(folder)) entries.push({ name: name + '/' + relative(folder, f), data: await readFile(f) });
    const out = join(ROOT, 'dist', name + '.zip');
    await writeFile(out, zip(entries));
    console.log('wrote ' + relative(ROOT, out) + ' (' + entries.length + ' files)');
  }
}
