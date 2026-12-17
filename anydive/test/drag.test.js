const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const { execute } = require("../app/pilot/execute");
const { parse } = require("../app/pilot/dsl");

function desktop(interrupt) {
  let pointer = { x: 20, y: 20 },
    clicked = false;
  const types = [];
  const lib = {
    func(name) {
      if (name === "CGEventCreateMouseEvent")
        return (_, type, p) => ({ type, p });
      if (name.includes("CGEventPost("))
        return (tap, { type, p }) => {
          types.push(type);
          pointer = p;
          if ((tap === 0 && [1, 3].includes(type)) || (interrupt && type === 6))
            clicked = true;
        };
      if (name.includes("SecondsSinceLastEventType"))
        return (state, type) =>
          state === 1 && type === 1 && clicked ? 0.009 : 10;
      return () => {};
    },
  };
  const module = {};
  vm.runInNewContext(
    fs.readFileSync(require.resolve("../app/native"), "utf8"),
    {
      module,
      process: { platform: "darwin" },
      require: (id) =>
        id === "koffi"
          ? { load: () => lib, struct: () => ({}) }
          : require("../app/input-guard"),
    },
  );
  const driver = module.exports;
  return {
    types,
    driver,
    bounds: { x: 0, y: 0, width: 1000, height: 1000 },
    point: () => pointer,
    taken: () => driver.physicalClick(),
    mode: "sensitive",
    speed: "fast",
  };
}
for (const command of ["drag 240,100", "down\nmove 240,100\nup"]) {
  test(
    "Mac drag does not trip the physical click guard: " +
      command.replaceAll("\n", " "),
    async () => {
      const ctx = desktop(false);
      await execute(parse(command), ctx, new AbortController().signal, {
        completed: 0,
      });
      assert.equal(ctx.types[0], 1);
      assert.ok(ctx.types.includes(6));
      assert.equal(ctx.types.at(-1), 2);
      assert.equal(ctx.point().x, 240);
    },
  );
  test(
    "Physical click during " +
      command.replaceAll("\n", " ") +
      " stops and releases immediately",
    async () => {
      const ctx = desktop(true);
      await assert.rejects(
        execute(parse(command + "\nclick"), ctx, new AbortController().signal, {
          completed: 0,
        }),
        /You took control/,
      );
      assert.deepEqual(ctx.types, [1, 6, 2]);
    },
  );
}
