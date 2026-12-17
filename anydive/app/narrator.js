class Narrator {
  constructor(
    spawn = require("node:child_process").spawn,
    platform = "darwin",
  ) {
    this.windows = platform === "win32";
    this.spawn = spawn;
  }
  stop() {
    const old = this.child;
    this.child = null;
    if (old && old.exitCode === null) old.kill();
  }
  say(text) {
    this.stop();
    if (typeof text !== "string" || !text.trim()) return;
    const executable = this.windows
      ? require("node:path").win32.join(
          process.env.SystemRoot || "C:\\Windows",
          "System32",
          "WindowsPowerShell",
          "v1.0",
          "powershell.exe",
        )
      : "/usr/bin/say";
    const args = this.windows
      ? [
          "-NoProfile",
          "-NonInteractive",
          "-Command",
          "[Console]::InputEncoding = [Text.Encoding]::UTF8; Add-Type -AssemblyName System.Speech; $voice = New-Object System.Speech.Synthesis.SpeechSynthesizer; try { $voice.Speak([Console]::In.ReadToEnd()) } finally { $voice.Dispose() }",
        ]
      : [];
    const child = (this.child = this.spawn(executable, args, {
      windowsHide: true,
      stdio: ["pipe", "ignore", "ignore"],
    }));
    const clear = () => {
      if (this.child === child) this.child = null;
    };
    child.once("error", clear);
    child.once("exit", clear);
    child.stdin.on("error", () => {});
    child.stdin.end(text.slice(0, 3000).replace(/[\[\]]/g, " "));
  }
}
module.exports = { Narrator };
