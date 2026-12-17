const { test } = require("node:test");
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const fs = require("node:fs/promises"),
  os = require("node:os"),
  path = require("node:path");
const { installed, Catalog, discover } = require("../app/applications");
const { local, validate } = require("../app/commands");
const { createText } = require("../app/documents");
const temp = async (t) => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "catalog-"));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  return root;
};
test("localized, previously unseen names work and ambiguous names fail closed", () => {
  const name = "随机" + randomUUID(),
    other = "Unseen " + randomUUID();
  installed.names = new Catalog([
    { names: [name, other, "shared"], path: "one" },
    { names: ["shared"], path: "two" },
  ]).names;
  assert.equal(installed.require(name), installed.require(other));
  assert.equal(local("打开" + name).text, name);
  assert.equal(
    local("open " + other.toUpperCase() + ".app").text,
    other.toLowerCase(),
  );
  assert.equal(local("打开" + name + "并继续"), undefined);
  assert.throws(
    () => validate([{ action: "open", text: "shared" }]),
    /Ambiguous/,
  );
  assert.equal(local("open browser"), undefined);
});
test("discovery reads desktop entry names without executing files", async (t) => {
  const root = await temp(t),
    dir = path.join(root, "applications");
  await fs.mkdir(dir);
  const name = randomUUID();
  await fs.writeFile(
    path.join(dir, "a.desktop"),
    "[Desktop Entry]\nType=Application\nName=" +
      name +
      "\nName[zh_CN]=模拟\n[Desktop Action Other]\nName=unrelated\n",
  );
  const apps = await discover(
    "linux",
    { XDG_DATA_HOME: root, XDG_DATA_DIRS: "relative" },
    root,
  );
  assert.equal(apps.require(name), apps.require("模拟"));
  assert(!apps.find("unrelated"));
});
test("documents have unique generated names and verified literal content", async (t) => {
  const dir = await temp(t),
    text = "../" + randomUUID() + "\n多行";
  const [a, b] = await Promise.all([
    createText(dir, text),
    createText(dir, "other"),
  ]);
  assert.notEqual(a, b);
  assert.equal(path.dirname(a), path.join(dir, "Documents"));
  assert.equal(await fs.readFile(a, "utf8"), text);
  if (process.platform !== "win32")
    assert.equal((await fs.stat(a)).mode & 0o077, 0);
});
