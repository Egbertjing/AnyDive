const path = require("node:path");
const fs = require("node:fs");
module.exports = async ({ electronPlatformName, packager }) => {
  if (
    process.platform !== "win32" ||
    electronPlatformName !== "win32" ||
    process.env.ELECTRON_BUILDER_NSIS_DIR
  )
    return;
  // The bundled .cmd wrapper reparses quoted -X strings, breaking OutFile on Windows.
  // Resolve the same verified bundle and let the builder start its executable directly.
  const { getMakeNsisPath } = require("app-builder-lib/out/toolsets/windows");
  const tool = await getMakeNsisPath(packager.config.toolsets.nsis);
  const directory = path.join(path.dirname(tool.path), "windows");
  if (
    tool.path.endsWith(".cmd") &&
    fs.existsSync(path.join(directory, "Bin", "makensis.exe"))
  )
    process.env.ELECTRON_BUILDER_NSIS_DIR = directory;
};
