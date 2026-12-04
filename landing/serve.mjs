#!/usr/bin/env node
/**
 * Local preview of dist/ that behaves like Netlify: pretty URLs (/privacy -> privacy.html),
 * the /* -> /index.html fallback, and the [[headers]] from netlify.toml, including the CSP,
 * so a policy violation shows up in the browser console before you deploy.
 *
 *   npm run build && npm run preview      -> http://localhost:4173
 */
import { createServer } from "node:http";
import { existsSync, readFileSync, realpathSync, statSync } from "node:fs";
import { dirname, extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = dirname(fileURLToPath(import.meta.url));
const DIST = realpathSync(join(ROOT, "dist"));
const PORT = Number(process.env.PORT || 4173);

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
  ".webmanifest": "application/manifest+json",
  ".xml": "application/xml; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
};

// Minimal reader for the [[headers]] blocks in netlify.toml (the format this project uses).
function readHeaderRules() {
  const rules = [];
  let current = null;
  for (const raw of readFileSync(join(ROOT, "netlify.toml"), "utf8").split(/\r?\n/)) {
    const line = raw.trim();
    if (line.startsWith("[[")) {
      current = line === "[[headers]]" ? { pattern: null, values: {} } : null;
      if (current) rules.push(current);
      continue;
    }
    if (!current || !line || line.startsWith("#") || line.startsWith("[")) continue;
    const match = line.match(/^([A-Za-z-]+)\s*=\s*"(.*)"$/);
    if (!match) continue;
    if (match[1] === "for") current.pattern = match[2];
    else current.values[match[1]] = match[2];
  }
  return rules.map((r) => ({
    test: new RegExp("^" + r.pattern.replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*") + "$"),
    values: r.values,
  }));
}
const RULES = readHeaderRules();

function locate(urlPath) {
  try {
    const path = decodeURIComponent(urlPath.split("?")[0]);
    if (path.includes("\0")) return null;
    const base = resolve(DIST, "." + path);
    if (base !== DIST && !base.startsWith(DIST + sep)) return null;
    const candidates = path.endsWith("/") ? [join(base, "index.html")] : [base, `${base}.html`, join(base, "index.html")];
    return candidates.find((candidate) => {
      if (!existsSync(candidate) || !statSync(candidate).isFile()) return false;
      // A symlink inside dist must not expose a file outside the published site.
      return realpathSync(candidate).startsWith(DIST + sep);
    }) ?? null;
  } catch {
    return null; // Malformed escape or missing file: use the normal fallback page.
  }
}

const server = createServer((req, res) => {
  const file = locate(req.url) ?? join(DIST, "index.html"); // SPA fallback, status 200 like Netlify
  const headers = { "Content-Type": TYPES[extname(file)] || "application/octet-stream" };
  for (const rule of RULES) {
    // Netlify matches header rules against the request path, not the file it serves.
    if (rule.test.test(req.url.split("?")[0])) Object.assign(headers, rule.values);
  }
  // Local preview is plain http: HSTS and upgrade-insecure-requests would break it, as they would on any http origin.
  delete headers["Strict-Transport-Security"];
  if (headers["Content-Security-Policy"]) {
    headers["Content-Security-Policy"] = headers["Content-Security-Policy"].replace(/;\s*upgrade-insecure-requests/, "");
  }
  try {
    const content = readFileSync(file);
    res.writeHead(200, headers);
    res.end(content);
  } catch {
    res.writeHead(500, { "Content-Type": "text/plain; charset=utf-8" });
    res.end("Site unavailable; rebuild the landing page.");
  }
}).listen(PORT, () => console.log(`Preview: http://localhost:${server.address().port}`));
