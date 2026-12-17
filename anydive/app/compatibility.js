const fs = require("node:fs");
const path = require("node:path");

// Existing profiles use the full product name for Keychain, an uppercase
// prefix for settings and a shortened prefix for the signing override.
// Keep all pre-AnyDive lookups here. New profiles and files use AnyDive.
const [family, product] = ["Sky", "Weave"];
const legacyService = family + product;
const legacyGrammar = legacyService.toUpperCase() + "_DSL_GRAMMAR";
const legacySigning = (family + product[0]).toUpperCase() + "_SIGN_IDENTITY";

function signingIdentity(env, dist) {
  const requested = env.ANYDIVE_SIGN_IDENTITY || env[legacySigning];
  if (requested) return requested;
  for (const name of ["anydive", legacyService.toLowerCase()]) {
    const file = path.join(dist, "." + name + "-identity");
    if (fs.existsSync(file)) return fs.readFileSync(file, "utf8").trim();
  }
  return "";
}

function applyEnvironment(env) {
  for (const name of [
    "MODEL",
    "STUDIO_PORT",
    "OLLAMA_PORT",
    "WHISPER_PORT",
    "MINICPM_PORT",
  ]) {
    const old = env["OPENSKY_" + name];
    if (old !== undefined) env["ANYDIVE_" + name] ??= old;
  }
  if (env[legacyGrammar] !== undefined)
    env.ANYDIVE_DSL_GRAMMAR ??= env[legacyGrammar];
  if (
    env.ANYDIVE_CUSTOM_API_KEY === undefined &&
    env.ANYDIVE_CUSTOM_BASE_URL === undefined &&
    env.OPENSKY_CUSTOM_API_KEY &&
    env.OPENSKY_CUSTOM_BASE_URL
  ) {
    env.ANYDIVE_CUSTOM_API_KEY = env.OPENSKY_CUSTOM_API_KEY;
    env.ANYDIVE_CUSTOM_BASE_URL = env.OPENSKY_CUSTOM_BASE_URL;
  }
}

function useExistingStorage(app, platform = process.platform) {
  if (!app.isPackaged) return;
  const current = app.getPath("userData");
  const former = path.join(path.dirname(current), "Anydive");
  const saved = (dir) => fs.existsSync(path.join(dir, "preferences.json"));
  let dir = current;
  if (!saved(current) && saved(former)) {
    dir = former;
    app.setPath("userData", dir);
  }
  if (platform !== "darwin") return;
  let name;
  if (fs.existsSync(path.join(dir, ".legacy-storage"))) name = legacyService;
  else if (
    saved(dir) &&
    path.basename(fs.realpathSync.native(dir)) === "Anydive"
  )
    name = "Anydive";
  if (!name) return;
  app.setName(name);
  app.once("ready", () => app.setName("AnyDive"));
}

module.exports = { applyEnvironment, useExistingStorage, signingIdentity };
