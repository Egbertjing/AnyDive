const test = require("node:test");
const assert = require("node:assert/strict");
const { screenFrame } = require("../app/screen-frame");
const display = {
  id: 27,
  bounds: { width: 1512, height: 982 },
  scaleFactor: 2,
};
const thumbnail = (value) => ({
  isEmpty: () => false,
  toJPEG(quality) {
    assert.equal(quality, 78);
    return Buffer.from(value);
  },
});
test("capture requests a new primary screen image for every observation without opening video", async () => {
  let count = 0;
  const capture = {
    async getSources(options) {
      assert.deepEqual(options, {
        types: ["screen"],
        thumbnailSize: { width: 1440, height: 935 },
      });
      return [
        { display_id: "1", thumbnail: thumbnail("wrong") },
        { display_id: "27", thumbnail: thumbnail(String(++count)) },
      ];
    },
  };
  for (const n of [1, 2])
    assert.equal(
      await screenFrame(capture, display),
      "data:image/jpeg;base64," + Buffer.from(String(n)).toString("base64"),
    );
});
test("a sole unidentified display works in portrait orientation", async () => {
  const capture = {
    async getSources({ thumbnailSize }) {
      assert.deepEqual(thumbnailSize, { width: 810, height: 1440 });
      return [{ display_id: "", thumbnail: thumbnail("ok") }];
    },
  };
  await screenFrame(capture, {
    ...display,
    bounds: { width: 1080, height: 1920 },
  });
});
test("missing, ambiguous, empty or unencodable screen images never reach a provider", async () => {
  const other = { display_id: "3", thumbnail: thumbnail("wrong") };
  for (const sources of [
    [],
    [other],
    [other, { ...other, display_id: "" }],
    [{ display_id: "27", thumbnail: { isEmpty: () => true } }],
    [{ display_id: "27", thumbnail: thumbnail("") }],
  ]) {
    await assert.rejects(
      screenFrame({ getSources: async () => sources }, display),
      /Could not/,
    );
  }
});
