// Vercel build step: writes assets/config.js from the KEDERGIZIS_API_URL environment variable.
import { writeFileSync } from "node:fs";

const raw = (process.env.KEDERGIZIS_API_URL || "").trim();
const hosted = !!process.env.VERCEL;

function fail(message) { console.error("build-config: " + message); process.exit(1); }

if (!raw) {
  // without it a separately hosted site would call itself and every request would fail
  if (hosted) fail("set KEDERGIZIS_API_URL to the public https address of the backend");
  console.log("build-config: KEDERGIZIS_API_URL not set, keeping the same-origin default");
} else {
  let url;
  try { url = new URL(raw); } catch { fail("KEDERGIZIS_API_URL is not a URL"); }
  if (url.username || url.password || url.search || url.hash || url.pathname !== "/") fail("KEDERGIZIS_API_URL must be only scheme and host");
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (hosted && (url.protocol !== "https:" || local)) fail("KEDERGIZIS_API_URL must be a public https address");
  writeFileSync(new URL("./assets/config.js", import.meta.url),
    `// written by build-config.mjs
export const API_BASE = ${JSON.stringify(url.origin)};
`);
  console.log("build-config: backend is " + url.origin);
}
