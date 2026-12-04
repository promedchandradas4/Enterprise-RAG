#!/usr/bin/env node
/**
 * Build + verify the landing page. No dependencies: Node 22+ only.
 *
 *   npm run build              -> dist/
 *   SITE_URL=https://x.y npm run build
 *
 * 1. Copies src/ to dist/.
 * 2. Replaces {{SITE_URL}} with the site's https origin. On Netlify this comes from the
 *    built-in URL variable (your primary domain); set SITE_URL to override it.
 * 3. Writes robots.txt and sitemap.xml.
 * 4. Fails the build if anything would break in production: plain-http URLs (mixed content),
 *    broken internal links or anchors, missing SEO tags, or inline code the CSP would block.
 */
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, extname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = dirname(fileURLToPath(import.meta.url));
const SRC = join(ROOT, "src");
const DIST = join(ROOT, "dist");
const TEXT_EXT = new Set([".html", ".css", ".js", ".webmanifest", ".xml", ".txt", ".svg"]);
const LOADED_EXT = new Set([".html", ".css", ".js", ".webmanifest", ".xml", ".svg"]);

const errors = [];
const warnings = [];
const fail = (msg) => errors.push(msg);

// ---------------------------------------------------------------- site URL
let siteUrl = (process.env.SITE_URL || process.env.URL || "").trim().replace(/\/+$/, "");
if (siteUrl && !/^https:\/\/[a-z0-9.-]+(:\d+)?$/i.test(siteUrl)) {
  console.error(`✖ SITE_URL / URL must be an https origin like https://example.com (got "${siteUrl}")`);
  process.exit(1);
}
if (!siteUrl) {
  warnings.push("No SITE_URL or URL set: canonical and Open Graph URLs are relative (fine for local preview only).");
}

// Local testing: python app.py serves port 7860; Docker Compose uses port 7861.
let appUrl = "http://localhost:7860";
const configuredAppUrl = (process.env.RAG_APP_URL || "").trim().replace(/\/+$/, "");
if (/^http:\/\/(?:localhost|127\.0\.0\.1):(?:7860|7861)$/i.test(configuredAppUrl)) {
  appUrl = configuredAppUrl;
}

// AWS: once HTTPS and login work on the server, uncomment this line and rebuild.
// appUrl = "https://ra-enterprise.duckdns.org";

if (!/^https?:\/\/[a-z0-9.-]+(:\d+)?$/i.test(appUrl)) {
  console.error(`✖ RAG_APP_URL must be an http or https origin like https://rag.example.com (got "${appUrl}")`);
  process.exit(1);
}

// ---------------------------------------------------------------- helpers
const walk = (dir) =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });
const rel = (path) => relative(DIST, path).split(sep).join("/");

// ---------------------------------------------------------------- 1) copy
rmSync(DIST, { recursive: true, force: true });
mkdirSync(DIST, { recursive: true });
cpSync(SRC, DIST, { recursive: true });

// ---------------------------------------------------------------- 2) substitute
for (const file of walk(DIST)) {
  if (!TEXT_EXT.has(extname(file))) continue;
  const text = readFileSync(file, "utf8");
  if (text.includes("{{SITE_URL}}")) writeFileSync(file, text.replaceAll("{{SITE_URL}}", siteUrl));
  if (text.includes("{{RAG_APP_URL}}")) writeFileSync(file, readFileSync(file, "utf8").replaceAll("{{RAG_APP_URL}}", appUrl));
}

// ---------------------------------------------------------------- 3) robots + sitemap
const pages = walk(DIST)
  .filter((f) => extname(f) === ".html")
  .map((f) => "/" + rel(f).replace(/index\.html$/, "").replace(/\.html$/, ""))
  .sort();
const today = new Date().toISOString().slice(0, 10);
writeFileSync(
  join(DIST, "robots.txt"),
  `User-agent: *\nAllow: /\n${siteUrl ? `\nSitemap: ${siteUrl}/sitemap.xml\n` : ""}`
);
if (siteUrl) {
  const urls = pages
    .map((p) => `  <url><loc>${siteUrl}${p}</loc><lastmod>${today}</lastmod></url>`)
    .join("\n");
  writeFileSync(
    join(DIST, "sitemap.xml"),
    `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`
  );
}

// ---------------------------------------------------------------- 4) verify
// XML namespace declarations (xmlns="http://...", xmlns:x="http://...") are identifiers, not
// requests, and many must stay http://. That includes ones added by tools, such as the
// C2PA content-credentials namespace in image metadata. CSS data: URIs carry them too (%3D = "=").
const NAMESPACE_DECL = /xmlns(?::[\w-]+)?(?:=|%3D)(?:"|'|%22|%27)?http:\/\/[^\s"'%>)]+/gi;

const resolveInternal = (url) => {
  let path;
  try {
    path = decodeURIComponent(url.split("#")[0].split("?")[0]);
  } catch {
    return null;
  }
  const target = resolve(DIST, "." + path);
  if (target !== DIST && !target.startsWith(DIST + sep)) return null;
  const candidates = path.endsWith("/")
    ? [join(target, "index.html")]
    : [target, `${target}.html`, join(target, "index.html")];
  return candidates.find((c) => existsSync(c) && statSync(c).isFile()) ?? null;
};
const idsIn = (html) => new Set([...html.matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]));

const htmlFiles = walk(DIST).filter((f) => extname(f) === ".html");
const idCache = new Map(htmlFiles.map((f) => [f, idsIn(readFileSync(f, "utf8"))]));

for (const file of walk(DIST)) {
  if (!TEXT_EXT.has(extname(file))) continue;
  const name = rel(file);
  let text = readFileSync(file, "utf8");

  if (text.includes("{{SITE_URL}}")) fail(`${name}: unreplaced {{SITE_URL}}`);
  // Mixed content only matters in what the browser loads (not in e.g. the font license texts).
  if (LOADED_EXT.has(extname(file))) {
    text = text.replace(NAMESPACE_DECL, "");
    const insecure = (text.match(/http:\/\/[^\s"'<>)]+/g) || []).filter(
      (url) => url.length > 7 && !/^http:\/\/(?:localhost|127\.0\.0\.1)(:\d+)?(?:\/|$)/i.test(url)
    );
    if (insecure.length) fail(`${name}: insecure http:// URL(s) would cause mixed content: ${[...new Set(insecure)].join(", ")}`);
  }

  if (extname(file) === ".css") {
    for (const [, url] of text.matchAll(/url\(\s*["']?(\/[^"')]+)["']?\s*\)/g)) {
      if (!resolveInternal(url)) fail(`${name}: url(${url}) does not exist`);
    }
  }

  if (extname(file) !== ".html") continue;
  const html = readFileSync(file, "utf8");

  // SEO essentials
  const must = {
    "<html lang>": /<html[^>]*\slang="[a-z-]+"/i,
    "<title>": /<title>[^<]{10,}<\/title>/,
    "meta viewport": /<meta name="viewport"/,
    "meta description": /<meta name="description" content="[^"]{50,}"/,
    "canonical": /<link rel="canonical" href="[^"]+"/,
    "og:title": /<meta property="og:title"/,
    "og:description": /<meta property="og:description"/,
    "og:image": /<meta property="og:image" content="[^"]+"/,
    "og:url": /<meta property="og:url"/,
    "twitter:card": /<meta name="twitter:card"/,
    "favicon": /<link rel="icon"/,
  };
  for (const [label, re] of Object.entries(must)) if (!re.test(html)) fail(`${name}: missing ${label}`);
  const h1s = html.match(/<h1[\s>]/gi) || [];
  if (h1s.length !== 1) fail(`${name}: expected exactly one <h1>, found ${h1s.length}`);

  // Content-Security-Policy compatibility (script-src/style-src 'self', no inline)
  if (/<script(?![^>]*\ssrc=)[^>]*>/i.test(html)) fail(`${name}: inline <script> is blocked by the CSP`);
  if (/\sstyle="/i.test(html)) fail(`${name}: inline style="" is blocked by the CSP`);
  if (/<style[\s>]/i.test(html)) fail(`${name}: <style> block is blocked by the CSP`);
  if (/\son[a-z]+="/i.test(html)) fail(`${name}: inline event handler is blocked by the CSP`);

  // Links and assets
  const ids = idCache.get(file);
  for (const [, attr, url] of html.matchAll(/\s(href|src)="([^"]+)"/g)) {
    if (url.startsWith("#")) {
      if (url.length > 1 && !ids.has(url.slice(1))) fail(`${name}: anchor ${url} has no matching id`);
      continue;
    }
    if (url.startsWith("//")) { fail(`${name}: protocol-relative URL ${url}`); continue; }
    if (url.startsWith("/")) {
      const target = resolveInternal(url);
      if (!target) { fail(`${name}: ${attr}="${url}" does not exist`); continue; }
      const hash = url.includes("#") ? url.split("#")[1] : "";
      if (hash && extname(target) === ".html" && !idCache.get(target)?.has(hash)) fail(`${name}: ${url} has no #${hash}`);
      continue;
    }
    if (/^(https:|mailto:|tel:)/.test(url)) continue;
    if (/^http:\/\/(?:localhost|127\.0\.0\.1)(:\d+)?(?:\/|$)/i.test(url)) continue;
    if (siteUrl && url.startsWith(siteUrl)) continue;
    fail(`${name}: unexpected ${attr}="${url}" (use root-relative /paths or https://)`);
  }
}

// ---------------------------------------------------------------- report
for (const w of warnings) console.warn(`⚠ ${w}`);
if (errors.length) {
  console.error(`✖ Build verification failed (${errors.length}):\n  - ${errors.join("\n  - ")}`);
  process.exit(1);
}
console.log(`✔ Built ${pages.length} pages to dist/ for ${siteUrl || "(relative URLs)"}: ${pages.join(", ")}`);
