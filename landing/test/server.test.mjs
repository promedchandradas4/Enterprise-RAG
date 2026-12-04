import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { request } from "node:http";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");

function get(port, path, method = "GET") {
  return new Promise((accept, reject) => {
    const req = request({ hostname: "127.0.0.1", port, path, method }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => { body += chunk; });
      res.on("end", () => accept({ status: res.statusCode, headers: res.headers, body }));
    });
    req.on("error", reject);
    req.end();
  });
}

test("preview serves pages and blocks files outside dist", async (t) => {
  const fixture = mkdtempSync(join(tmpdir(), "enterprise-rag-preview-"));
  const dist = join(fixture, "dist");
  mkdirSync(dist);
  mkdirSync(join(fixture, "dist-private"));
  copyFileSync(join(ROOT, "serve.mjs"), join(fixture, "serve.mjs"));
  copyFileSync(join(ROOT, "netlify.toml"), join(fixture, "netlify.toml"));
  writeFileSync(join(dist, "index.html"), "Public home");
  writeFileSync(join(dist, "privacy.html"), "Privacy page");
  writeFileSync(join(fixture, "dist-private", "secret.txt"), "PRIVATE_CONTENT");
  const child = spawn(process.execPath, [join(fixture, "serve.mjs")], {
    env: { ...process.env, PORT: "0" }, windowsHide: true, stdio: ["ignore", "pipe", "pipe"],
  });
  const exited = once(child, "exit");
  t.after(async () => {
    child.kill();
    await exited;
    assert.equal(dirname(resolve(fixture)), resolve(tmpdir()));
    rmSync(fixture, { recursive: true, force: true });
  });
  const port = await new Promise((accept, reject) => {
    const timer = setTimeout(() => reject(new Error("Preview did not start")), 10_000);
    child.stdout.on("data", (chunk) => {
      const match = String(chunk).match(/localhost:(\d+)/);
      if (match) { clearTimeout(timer); accept(Number(match[1])); }
    });
    child.once("error", (error) => { clearTimeout(timer); reject(error); });
    child.once("exit", (code) => { clearTimeout(timer); reject(new Error(`Preview exited (${code})`)); });
  });

  await t.test("pretty URLs, fallback and security headers", async () => {
    const privacy = await get(port, "/privacy?from=test");
    assert.equal(privacy.status, 200);
    assert.equal(privacy.body, "Privacy page");
    assert.equal(privacy.headers["x-content-type-options"], "nosniff");
    assert.match(privacy.headers["content-security-policy"], /object-src 'none'/);
    assert.equal(privacy.headers["strict-transport-security"], undefined);
    assert.doesNotMatch(privacy.headers["content-security-policy"], /upgrade-insecure-requests/);
    assert.equal((await get(port, "/unknown")).body, "Public home");
    assert.equal((await get(port, "/privacy", "HEAD")).body, "");
  });

  await t.test("encoded traversal and malformed paths cannot leak sibling files", async () => {
    for (const path of ["/../dist-private/secret.txt", "/%2e%2e/dist-private/secret.txt",
      "/%2e%2e%5cdist-private%5csecret.txt", "/%ZZ", "/%00"]) {
      const response = await get(port, path);
      assert.equal(response.body, "Public home", path);
    }
    assert.equal((await get(port, "/")).status, 200);
  });

  await t.test("symlinks cannot expose files outside the published directory", async (symlinkTest) => {
    try {
      symlinkSync(join(fixture, "dist-private"), join(dist, "outside"), "junction");
    } catch (error) {
      if (error.code === "EPERM") return symlinkTest.skip("OS does not permit symlinks");
      throw error;
    }
    assert.equal((await get(port, "/outside/secret.txt")).body, "Public home");
  });
});
