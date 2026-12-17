const { execFileSync } = require("node:child_process");
const { mkdtempSync, readFileSync, rmSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join, resolve } = require("node:path");

function probe(bundle, flag) {
  const dir = mkdtempSync(join(tmpdir(), "anydive-check-"));
  const output = join(dir, "result");
  const errors = join(dir, "errors");
  try {
    execFileSync(
      "/usr/bin/open",
      [
        "-n",
        "-g",
        "-W",
        "--stdout",
        output,
        "--stderr",
        errors,
        bundle,
        "--args",
        flag,
        ...(flag === "--test-screen-frame" && process.argv.includes("--stream")
          ? ["--test-stream"]
          : []),
      ],
      { timeout: 30000 },
    );
    const data = readFileSync(output, "utf8").trim();
    if (!data)
      throw Error(
        readFileSync(errors, "utf8").trim() || "No diagnostic result.",
      );
    return JSON.parse(data);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

if (process.platform !== "darwin") throw Error("Requires macOS.");
const args = process.argv.slice(2);
const bundle = resolve(
  args.find((arg) => arg.endsWith(".app")) ??
    join(__dirname, "../dist/mac-" + process.arch + "/AnyDive.app"),
);
const status = probe(bundle, "--desktop-access-status");
console.log(status);
if (status.screen === "ready" && args.includes("--frame")) {
  const size = probe(bundle, "--test-screen-frame");
  if (!(size.width > 0 && size.height > 0)) throw Error("No screen image.");
  console.log(size);
}
if (status.screen !== "ready" || status.input !== "ready") process.exitCode = 1;
