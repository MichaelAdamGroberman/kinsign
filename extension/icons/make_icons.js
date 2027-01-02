// Draws the toolbar icons: a white shield with an exclamation mark on dark blue.
// Run with: node extension/icons/make_icons.js
const fs = require('fs');
const path = require('path');
const zlib = require('zlib');

const crcTable = Array.from({ length: 256 }, (_, n) => {
  for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
  return n >>> 0;
});
const crc = (buf) => (buf.reduce((c, b) => crcTable[(c ^ b) & 255] ^ (c >>> 8), 0xffffffff) ^ 0xffffffff) >>> 0;

function chunk(type, data) {
  const body = Buffer.concat([Buffer.from(type), data]);
  const out = Buffer.alloc(body.length + 8);
  out.writeUInt32BE(data.length, 0);
  body.copy(out, 4);
  out.writeUInt32BE(crc(body), out.length - 4);
  return out;
}

// Colour at a point in a unit square.
function colour(x, y) {
  const half = y < 0.5 ? 0.36 : 0.36 * Math.sqrt(Math.max(0, 1 - ((y - 0.5) / 0.42) ** 2));
  const shield = y > 0.12 && y < 0.92 && Math.abs(x - 0.5) < half;
  const mark = Math.abs(x - 0.5) < 0.065 && ((y > 0.25 && y < 0.57) || (y > 0.65 && y < 0.77));
  if (shield) return mark ? [10, 77, 140, 255] : [255, 255, 255, 255];
  return [10, 77, 140, 255];
}

for (const size of [16, 32, 48, 128]) {
  const rows = Buffer.alloc(size * (size * 4 + 1));
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const sum = [0, 0, 0, 0];
      for (let s = 0; s < 16; s++) {
        colour((x + ((s % 4) + 0.5) / 4) / size, (y + (Math.floor(s / 4) + 0.5) / 4) / size)
          .forEach((v, i) => { sum[i] += v; });
      }
      sum.forEach((v, i) => { rows[y * (size * 4 + 1) + 1 + x * 4 + i] = Math.round(v / 16); });
    }
  }
  const header = Buffer.alloc(13);
  header.writeUInt32BE(size, 0);
  header.writeUInt32BE(size, 4);
  header.set([8, 6, 0, 0, 0], 8);
  fs.writeFileSync(path.join(__dirname, `icon${size}.png`), Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk('IHDR', header), chunk('IDAT', zlib.deflateSync(rows)), chunk('IEND', Buffer.alloc(0)),
  ]));
}
