const { test } = require("node:test");
const assert = require("node:assert/strict");

Object.defineProperty(process, "platform", { value: "win32" });
const sent = [],
  mouse = [],
  down = new Set();
const user32 = {
  func: (signature) =>
    signature.includes("GetAsyncKeyState")
      ? (vk) => (down.has(vk) ? -32768 : 0)
      : signature.includes("mouse_event")
        ? (...args) => mouse.push(args)
        : signature.includes("SendInput")
          ? (count, input) => {
              sent.push(Buffer.from(input));
              return count;
            }
          : () => 1,
};
const koffi = require.resolve("koffi");
require.cache[koffi] = {
  id: koffi,
  filename: koffi,
  loaded: true,
  exports: { load: () => user32 },
};
const driver = require("../app/native");

test("Pilot recognises its own drag and held modifier but yields to manual input", () => {
  driver.mouseButton({}, true);
  down.add(1);
  assert.equal(driver.physicalClick(), false);
  down.add(2);
  assert.equal(driver.physicalClick(), true);
  down.delete(2);
  driver.mouseButton({}, false);
  assert.equal(driver.physicalClick(), true);
  down.clear();
  driver.modifier("shift", true);
  down.add(16);
  down.add(160);
  assert.equal(driver.typing(), false);
  down.add(161);
  assert.equal(driver.typing(), true);
  down.delete(161);
  driver.modifier("shift", false);
  assert.equal(driver.typing(), true);
  down.clear();
  sent.length = 0;
  driver.scroll(-120, 40);
  assert.deepEqual(
    mouse.splice(0).map((a) => [a[0], a[3]]),
    [
      [2, 0],
      [4, 0],
      [2048, 120],
      [4096, 40],
    ],
  );
});
const events = () =>
  sent
    .splice(0)
    .map((b) => ({ vk: b.readUInt16LE(8), flags: b.readUInt32LE(12) }));

test("Windows marks navigation keys as extended so Shift survives Num Lock", () => {
  driver.press("shift+home");
  assert.deepEqual(events(), [
    { vk: 16, flags: 0 },
    { vk: 36, flags: 1 },
    { vk: 36, flags: 3 },
    { vk: 16, flags: 2 },
  ]);
  driver.press("ctrl+shift+left");
  assert.deepEqual(events(), [
    { vk: 17, flags: 0 },
    { vk: 16, flags: 0 },
    { vk: 37, flags: 1 },
    { vk: 37, flags: 3 },
    { vk: 16, flags: 2 },
    { vk: 17, flags: 2 },
  ]);
  const navigation = {
    pageup: 33,
    pagedown: 34,
    end: 35,
    home: 36,
    left: 37,
    up: 38,
    right: 39,
    down: 40,
    delete: 46,
  };
  for (const [name, vk] of Object.entries(navigation)) {
    driver.press(name);
    assert.deepEqual(events(), [
      { vk, flags: 1 },
      { vk, flags: 3 },
    ]);
  }
  for (const [name, vk] of [
    ["enter", 13],
    ["a", 65],
  ]) {
    driver.press(name);
    assert.deepEqual(events(), [
      { vk, flags: 0 },
      { vk, flags: 2 },
    ]);
  }
  driver.type("!%&'(");
  for (const { vk, flags } of events())
    assert.ok(vk === 0 && (flags === 4 || flags === 6));
});
