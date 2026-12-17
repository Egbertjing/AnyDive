const fs = require("node:fs");
const path = require("node:path");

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
  if (env.SKYWEAVE_DSL_GRAMMAR !== undefined)
    env.ANYDIVE_DSL_GRAMMAR ??= env.SKYWEAVE_DSL_GRAMMAR;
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
  if (fs.existsSync(path.join(dir, ".legacy-storage"))) name = "SkyWeave";
  else if (
    saved(dir) &&
    path.basename(fs.realpathSync.native(dir)) === "Anydive"
  )
    name = "Anydive";
  if (!name) return;
  app.setName(name);
  app.once("ready", () => app.setName("AnyDive"));
}

module.exports = { applyEnvironment, useExistingStorage };
