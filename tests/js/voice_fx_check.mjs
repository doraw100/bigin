// Checks mochi/admin/static/voice-fx.js outside a browser: run with `node tests/js/voice_fx_check.mjs`.
// A 220 Hz tone through the shifter should come out at 220 * ratio Hz (within one step of the
// 40 ms slices, (ratio - 1) * 25 Hz: the slices put the strongest line on that grid), about as loud.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const src = readFileSync(fileURLToPath(new URL("../../mochi/admin/static/voice-fx.js", import.meta.url)), "utf8");
const rate = 24000;
let Cls = null;
new Function("AudioWorkletProcessor", "registerProcessor", "sampleRate", src)(
  class {}, (_name, c) => { Cls = c; }, rate);

function run(ratio, hz = 220, seconds = 1) {
  const block = 128, fx = new Cls(), n = Math.floor(rate * seconds / block) * block, out = new Float32Array(n);
  for (let s = 0; s < n; s += block) {
    const inp = new Float32Array(block).map((_, i) => 0.5 * Math.sin(2 * Math.PI * hz * (s + i) / rate));
    const o = [new Float32Array(block)];
    fx.process([[inp]], [o], { ratio: [ratio] });
    out.set(o[0], s);
  }
  const tail = out.subarray(rate * 0.2);            // skip the start
  let sq = 0;
  for (const v of tail) sq += v * v;
  let best = 0, bestHz = 0;                          // the strongest frequency (a slow scan is fine here)
  for (let f = 100; f <= 500; f += 1) {
    let re = 0, im = 0;
    for (let i = 0; i < tail.length; i++) { re += tail[i] * Math.cos(2 * Math.PI * f * i / rate); im += tail[i] * Math.sin(2 * Math.PI * f * i / rate); }
    if (re * re + im * im > best) { best = re * re + im * im; bestHz = f; }
  }
  return { hz: bestHz, rms: Math.sqrt(sq / tail.length) };
}

let bad = 0;
for (const ratio of [1, 1.26, 1.59]) {
  const r = run(ratio);
  const ok = Math.abs(r.hz - 220 * ratio) <= Math.max(3, Math.abs(ratio - 1) * 25) && r.rms > 0.28 && r.rms < 0.45;
  console.log(`ratio ${ratio}: ${r.hz.toFixed(1)} Hz (want ${(220 * ratio).toFixed(1)}), loudness ${r.rms.toFixed(3)} ${ok ? "ok" : "BAD"}`);
  if (!ok) bad++;
}
process.exit(bad ? 1 : 0);
