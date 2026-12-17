class Narrator {
  constructor(spawn = require("node:child_process").spawn) {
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
    const child = (this.child = this.spawn("/usr/bin/say", [], {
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
