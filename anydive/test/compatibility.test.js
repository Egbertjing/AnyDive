const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const {
  applyEnvironment,
  useExistingStorage,
  signingIdentity,
} = require("../app/compatibility");

test("use legacy credentials only as a pair, never with a different endpoint", () => {
  const old = {
    OPENSKY_CUSTOM_API_KEY: "sample",
    OPENSKY_CUSTOM_BASE_URL: "https://old.example.org",
    OPENSKY_MODEL: "previous",
  };
  const env = { ...old, ANYDIVE_MODEL: "current" };
  applyEnvironment(env);
  assert.equal(env.ANYDIVE_CUSTOM_API_KEY, "sample");
  assert.equal(env.ANYDIVE_CUSTOM_BASE_URL, old.OPENSKY_CUSTOM_BASE_URL);
  assert.equal(env.ANYDIVE_MODEL, "current");
  const other = { ...old, ANYDIVE_CUSTOM_BASE_URL: "https://new.example.org" };
  applyEnvironment(other);
  assert.equal(other.ANYDIVE_CUSTOM_API_KEY, undefined);
});

test("retain the existing macOS keychain service until ready", (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "anydive-data-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const old = path.join(root, "Anydive");
  fs.mkdirSync(old);
  fs.writeFileSync(path.join(old, "preferences.json"), "{}");
  for (const [marked, override, expected] of [
    [false, "OtherProfile", "Anydive"],
    [true, undefined, undefined],
    [true, "PreviousApp", "PreviousApp"],
  ]) {
    if (marked) fs.writeFileSync(path.join(old, ".legacy-storage"), "");
    let data = path.join(root, "AnyDive");
    const app = Object.assign(new EventEmitter(), {
      isPackaged: true,
      getPath: () => data,
      setPath: (_, p) => {
        data = p;
      },
      setName: (n) => {
        app.name = n;
      },
    });
    useExistingStorage(app, "darwin", {
      ANYDIVE_LEGACY_KEYCHAIN_NAME: override,
    });
    assert.equal(app.name, expected);
    assert.equal(
      fs.readFileSync(path.join(data, "preferences.json"), "utf8"),
      "{}",
    );
    app.emit("ready");
    assert.equal(app.name, expected ? "AnyDive" : undefined);
  }
});

test("fresh installs never switch to another Keychain service", (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "anydive-new-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  useExistingStorage(
    {
      isPackaged: true,
      getPath: () => path.join(root, "AnyDive"),
      setName: () => assert.fail("unexpected service change"),
    },
    "darwin",
  );
});

test("an explicit signing identity wins over the saved fingerprint", (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "anydive-sign-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  fs.writeFileSync(path.join(dir, ".other-identity"), "unrelated");
  assert.equal(signingIdentity({}, dir), "");
  fs.writeFileSync(path.join(dir, ".anydive-identity"), "saved\n");
  assert.equal(signingIdentity({}, dir), "saved");
  assert.equal(
    signingIdentity({ ANYDIVE_SIGN_IDENTITY: "explicit" }, dir),
    "explicit",
  );
});
