#!/usr/bin/env node
/**
 * Batch Remotion 4 still extractor with content-hashed bundle caching
 * and single-browser concurrent `renderStill()` workers.
 *
 * Usage:
 *   node helpers/_internal/remotion_batch_stills.mjs --spec <spec.json> [--out <result.json>]
 */
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import path from "node:path";
import { createRequire } from "node:module";

const MIME_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".mjs": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".woff2": "font/woff2",
  ".woff": "font/woff",
  ".ttf": "font/ttf",
  ".mp4": "video/mp4",
  ".webm": "video/webm",
  ".mp3": "audio/mpeg",
  ".wav": "audio/wav",
};

function startBundleServer(bundleDir) {
  const root = path.resolve(bundleDir);
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      try {
        const rawUrl = (req.url || "/").split("?")[0];
        let rel = decodeURIComponent(rawUrl);
        if (rel === "/" || rel === "") rel = "/index.html";
        const target = path.resolve(root, "." + rel);
        if (target !== root && !target.startsWith(root + path.sep)) {
          res.writeHead(403);
          res.end("Forbidden");
          return;
        }
        let filePath = target;
        if (fs.existsSync(filePath) && fs.statSync(filePath).isDirectory()) {
          filePath = path.join(filePath, "index.html");
        }
        if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) {
          res.writeHead(404);
          res.end("Not found");
          return;
        }
        const ext = path.extname(filePath).toLowerCase();
        const mime = MIME_TYPES[ext] || "application/octet-stream";
        const stat = fs.statSync(filePath);
        res.writeHead(200, {
          "Content-Type": mime,
          "Content-Length": stat.size,
          "Cache-Control": "public, max-age=3600",
          "Access-Control-Allow-Origin": "*",
        });
        if (req.method === "HEAD") {
          res.end();
          return;
        }
        fs.createReadStream(filePath).pipe(res);
      } catch {
        if (!res.headersSent) res.writeHead(500);
        res.end("Server error");
      }
    });
    server.once("error", reject);
    server.listen({ port: 0, host: "127.0.0.1" }, () => {
      const addr = server.address();
      const port = addr && typeof addr === "object" ? addr.port : 0;
      resolve({
        url: `http://127.0.0.1:${port}`,
        close: () =>
          new Promise((resClose) => {
            server.close(() => resClose());
          }),
      });
    });
  });
}

const allocatedPorts = new Set();
let portAllocChain = Promise.resolve();

function checkPortFree(port, host) {
  return new Promise((resolve) => {
    const srv = net.createServer();
    srv.unref();
    srv.once("error", (err) => {
      if (err && (err.code === "EAFNOSUPPORT" || err.code === "EADDRNOTAVAIL")) {
        resolve(true);
      } else {
        resolve(false);
      }
    });
    srv.listen({ port, host }, () => {
      srv.close(() => resolve(true));
    });
  });
}

function getFreePortOnce() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.once("error", reject);
    srv.listen({ port: 0, host: "127.0.0.1" }, () => {
      const addr = srv.address();
      const port = addr && typeof addr === "object" ? addr.port : 0;
      srv.close((err) => {
        if (err) reject(err);
        else resolve(port);
      });
    });
  });
}

async function getFreePort() {
  const prev = portAllocChain;
  let release;
  portAllocChain = new Promise((resolve) => {
    release = resolve;
  });
  await prev;
  try {
    for (let attempt = 0; attempt < 32; attempt += 1) {
      const port = await getFreePortOnce();
      if (!port || allocatedPorts.has(port)) continue;
      if (!(await checkPortFree(port, "::1"))) continue;
      allocatedPorts.add(port);
      return port;
    }
    throw new Error("Unable to allocate a free ephemeral localhost TCP port");
  } finally {
    release();
  }
}

function parseArgs(argv) {
  const out = {};
  for (let i = 2; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--spec" && i + 1 < argv.length) {
      out.spec = argv[++i];
    } else if (arg === "--out" && i + 1 < argv.length) {
      out.out = argv[++i];
    }
  }
  return out;
}

function writeResult(outPath, payload) {
  const json = JSON.stringify(payload, null, 2) + "\n";
  if (outPath) {
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    const tmpOut = `${outPath}.tmp-${process.pid}`;
    fs.writeFileSync(tmpOut, json, "utf8");
    fs.renameSync(tmpOut, outPath);
  }
  process.stdout.write(json);
}

function isBundleValid(bundleDir) {
  return (
    fs.existsSync(path.join(bundleDir, "index.html")) &&
    fs.existsSync(path.join(bundleDir, ".vc-bundle-ready.json"))
  );
}

function loadTsconfigAliases(remotionDir) {
  const tsPath = path.join(remotionDir, "tsconfig.json");
  if (!fs.existsSync(tsPath)) return {};
  try {
    const raw = fs.readFileSync(tsPath, "utf8");
    const cleaned = raw
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/^\s*\/\/.*$/gm, "");
    const doc = JSON.parse(cleaned);
    const opts = doc && typeof doc.compilerOptions === "object" ? doc.compilerOptions : null;
    if (!opts || !opts.paths || typeof opts.paths !== "object") return {};
    const baseUrl =
      typeof opts.baseUrl === "string" && opts.baseUrl.trim()
        ? path.resolve(remotionDir, opts.baseUrl)
        : remotionDir;
    const aliases = {};
    for (const [key, targets] of Object.entries(opts.paths)) {
      if (!Array.isArray(targets) || !targets.length || typeof targets[0] !== "string") continue;
      if (key === "*") continue;
      const cleanKey = key.endsWith("/*") ? key.slice(0, -2) : key;
      const cleanTarget = targets[0].endsWith("/*") ? targets[0].slice(0, -2) : targets[0];
      if (cleanKey) {
        aliases[cleanKey] = path.resolve(baseUrl, cleanTarget);
      }
    }
    return aliases;
  } catch {
    return {};
  }
}

async function main() {
  const args = parseArgs(process.argv);
  if (!args.spec) {
    const errPayload = { ok: false, code: "INVALID_ARGS", error: "Missing --spec <path>" };
    writeResult(args.out, errPayload);
    process.exit(2);
  }

  const spec = JSON.parse(fs.readFileSync(path.resolve(args.spec), "utf8"));
  const outPath = args.out ? path.resolve(args.out) : spec.resultPath ? path.resolve(spec.resultPath) : null;
  const runtimeHome = path.resolve(spec.runtimeHome);
  const runtimePkg = path.join(runtimeHome, "package.json");
  const runtimeNm = path.join(runtimeHome, "node_modules");

  let bundle;
  let openBrowser;
  let selectComposition;
  let renderStill;
  try {
    const req = createRequire(runtimePkg);
    ({ bundle } = req("@remotion/bundler"));
    ({ openBrowser, selectComposition, renderStill } = req("@remotion/renderer"));
  } catch (err) {
    writeResult(outPath, {
      ok: false,
      code: "MISSING_RUNTIME_PACKAGE",
      error: `External Runtime Shell missing @remotion/bundler or @remotion/renderer at ${runtimeHome}: ${
        err && err.message ? err.message : String(err)
      }`,
      results: [],
    });
    process.exit(1);
  }

  const remotionDir = path.resolve(spec.remotionDir);
  const entryPoint = path.resolve(spec.entryFile);
  const publicDir = spec.publicDir ? path.resolve(spec.publicDir) : null;
  const bundleDir = path.resolve(spec.bundleDir);
  const targets = Array.isArray(spec.targets) ? spec.targets : [];
  const requestedConcurrency = Math.max(1, Math.min(4, Number(spec.concurrency) || 4));
  const concurrency = Math.max(1, Math.min(requestedConcurrency, Math.max(1, targets.length)));
  const tsAliases = loadTsconfigAliases(remotionDir);

  let tmpBundleDir = null;
  let browser = null;
  let bundleServer = null;
  let shuttingDown = false;

  const cleanup = async () => {
    if (browser) {
      const b = browser;
      browser = null;
      try {
        await b.close({ silent: true });
      } catch {
        // ignore close errors during cleanup
      }
    }
    if (bundleServer) {
      const srv = bundleServer;
      bundleServer = null;
      try {
        await srv.close();
      } catch {
        // ignore static server close errors
      }
    }
    if (tmpBundleDir && fs.existsSync(tmpBundleDir)) {
      try {
        fs.rmSync(tmpBundleDir, { recursive: true, force: true });
      } catch {
        // ignore temp cleanup errors
      }
    }
  };

  const onSignal = (sig) => {
    if (shuttingDown) return;
    shuttingDown = true;
    cleanup().finally(() => {
      process.exit(sig === "SIGINT" ? 130 : 143);
    });
  };
  process.on("SIGINT", onSignal);
  process.on("SIGTERM", onSignal);

  try {
    let bundleCacheHit = isBundleValid(bundleDir);
    if (!bundleCacheHit) {
      const cacheRoot = path.dirname(bundleDir);
      fs.mkdirSync(cacheRoot, { recursive: true });
      tmpBundleDir = path.join(cacheRoot, `.tmp-remotion-bundle-${process.pid}-${Date.now()}`);

      const webpackOverride = (currentConfiguration) => {
        const resolve = currentConfiguration.resolve || {};
        const resolveLoader = currentConfiguration.resolveLoader || {};
        const modules = Array.isArray(resolve.modules) ? [...resolve.modules] : ["node_modules"];
        if (!modules.includes(runtimeNm)) modules.push(runtimeNm);
        const loaderModules = Array.isArray(resolveLoader.modules)
          ? [...resolveLoader.modules]
          : ["node_modules"];
        if (!loaderModules.includes(runtimeNm)) loaderModules.push(runtimeNm);
        const alias = { ...(resolve.alias || {}), ...tsAliases };
        return {
          ...currentConfiguration,
          cache: false,
          resolve: { ...resolve, modules, alias },
          resolveLoader: { ...resolveLoader, modules: loaderModules },
        };
      };

      await bundle({
        entryPoint,
        outDir: tmpBundleDir,
        publicDir: publicDir && fs.existsSync(publicDir) ? publicDir : null,
        enableCaching: false,
        ignoreRegisterRootWarning: true,
        webpackOverride,
      });

      fs.writeFileSync(
        path.join(tmpBundleDir, ".vc-bundle-ready.json"),
        JSON.stringify({ readyAt: new Date().toISOString(), entryPoint }, null, 2) + "\n",
        "utf8",
      );

      if (fs.existsSync(bundleDir) && !isBundleValid(bundleDir)) {
        fs.rmSync(bundleDir, { recursive: true, force: true });
      }
      if (!fs.existsSync(bundleDir)) {
        try {
          fs.renameSync(tmpBundleDir, bundleDir);
          tmpBundleDir = null;
        } catch (renameErr) {
          if (!isBundleValid(bundleDir)) {
            throw renameErr;
          }
        }
      }
      if (tmpBundleDir && fs.existsSync(tmpBundleDir)) {
        fs.rmSync(tmpBundleDir, { recursive: true, force: true });
        tmpBundleDir = null;
      }
    }

    const browserOpts = { logLevel: "error" };
    const useExplicitBrowser =
      spec.browserExecutable && spec.browserSource !== "remotion-managed";
    if (useExplicitBrowser) {
      browserOpts.browserExecutable = path.resolve(spec.browserExecutable);
    }

    const isTransientNavigationError = (err) => {
      const msg = String((err && err.message) || err || "");
      return /but got no response|ECONNRESET|ERR_CONNECTION_|Target closed|Execution context was destroyed|Navigating frame was detached/i.test(
        msg,
      );
    };

    const withRetry = async (
      fn,
      { attempts = 3, delayMs = 150, shouldRetry = isTransientNavigationError } = {},
    ) => {
      for (let attempt = 0; attempt < attempts; attempt += 1) {
        try {
          return await fn(attempt);
        } catch (err) {
          if (!shouldRetry(err) || attempt === attempts - 1) {
            throw err;
          }
          await new Promise((r) => setTimeout(r, delayMs * (attempt + 1)));
        }
      }
      throw new Error("withRetry exhausted unexpectedly");
    };

    browser = await openBrowser("chrome", browserOpts);
    bundleServer = await startBundleServer(bundleDir);

    const composition = await withRetry(async () => {
      const selectPort = await getFreePort();
      return selectComposition({
        serveUrl: bundleServer.url,
        id: String(spec.compositionId),
        port: selectPort,
        puppeteerInstance: browser,
        browserExecutable: useExplicitBrowser ? browserOpts.browserExecutable : null,
        logLevel: "error",
      });
    });

    const results = new Array(targets.length);
    let nextIdx = 0;

    const runWorker = async () => {
      while (true) {
        const idx = nextIdx;
        nextIdx += 1;
        if (idx >= targets.length) break;
        const t = targets[idx];
        const outPng = path.resolve(t.outPng);
        const frame = Number(t.frame);
        fs.mkdirSync(path.dirname(outPng), { recursive: true });
        try {
          await withRetry(async () => {
            const stillPort = await getFreePort();
            await renderStill({
              composition,
              serveUrl: bundleServer.url,
              port: stillPort,
              output: outPng,
              frame,
              imageFormat: "png",
              overwrite: true,
              puppeteerInstance: browser,
              browserExecutable: useExplicitBrowser ? browserOpts.browserExecutable : null,
              logLevel: "error",
            });
          });
          results[idx] = {
            shotId: String(t.shotId),
            frame,
            outPng,
            ok: true,
          };
        } catch (err) {
          results[idx] = {
            shotId: String(t.shotId),
            frame,
            outPng,
            ok: false,
            error: String((err && err.message) || err),
          };
        }
      }
    };

    await Promise.all(Array.from({ length: concurrency }, () => runWorker()));

    const allOk = results.every((r) => r && r.ok);
    writeResult(outPath, {
      ok: allOk,
      bundleCacheHit,
      bundleDir,
      concurrency,
      results,
    });
    if (!allOk) {
      process.exitCode = 1;
    }
  } finally {
    process.removeListener("SIGINT", onSignal);
    process.removeListener("SIGTERM", onSignal);
    await cleanup();
  }
}

main().catch((err) => {
  const args = parseArgs(process.argv);
  let outPath = args.out ? path.resolve(args.out) : null;
  if (!outPath && args.spec) {
    try {
      const spec = JSON.parse(fs.readFileSync(path.resolve(args.spec), "utf8"));
      if (spec.resultPath) outPath = path.resolve(spec.resultPath);
    } catch {
      // ignore
    }
  }
  writeResult(outPath, {
    ok: false,
    code: "BATCH_STILLS_FAILED",
    error: String((err && err.stack) || err),
    results: [],
  });
  process.exit(1);
});
