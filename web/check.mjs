// Vercel build step: fail the deploy if the static bundle is incomplete or malformed.
import { readFileSync, statSync } from "node:fs";

const at = (f) => new URL(`./public/${f}`, import.meta.url);
const html = readFileSync(at("index.html"), "utf8");
// /_vercel/* is served by Vercel at runtime, so it has no local file.
for (const [, ref] of html.matchAll(/(?:src|href)="\/(?!_vercel\/)([^"]+)"/g)) statSync(at(ref));
const { dramas, clusters, tags, eras, regions } = JSON.parse(readFileSync(at("dramas.json"), "utf8"));
const bad = dramas.filter((d) => !d.t || !d.o || !clusters[d.c] || !eras[d.e] || !(d.reg === -1 || regions[d.reg]) || d.g.some((t) => !tags[t]) ||
  d.n.length !== 20 || d.n.some((j) => !dramas[j]) || d.p.some((v) => !(Math.abs(v) <= 1.0001)));
if (!dramas.length || bad.length) throw new Error(`${bad.length} malformed dramas of ${dramas.length}`);
for (const f of ["app.js", "style.css"])
  for (const [url] of readFileSync(at(f), "utf8").matchAll(/https?:\/\/[^"'`\s)]+/g))
    if (!/bgm\.tv|mydramalist\.com/.test(url)) throw new Error(`unexpected external URL in ${f}: ${url}`);
console.log(`ok: ${dramas.length} dramas, ${clusters.length} clusters, ${(statSync(at("dramas.json")).size / 1e6).toFixed(2)} MB data`);
