const test = require("node:test");
const assert = require("node:assert/strict");
const { OpenAIResponses } = require("../app/vercel");
const { saveConfig } = require("../app/providers");
const call = {
  type: "function_call",
  id: "fc_1",
  call_id: "call_1",
  status: "completed",
  name: "desktop",
  arguments: JSON.stringify({
    steps: [{ action: "press", text: "primary+space" }],
  }),
};
const answer = {
  type: "message",
  role: "assistant",
  status: "completed",
  content: [{ type: "output_text", text: "Ready" }],
};
const completed = (...output) => ({ status: "completed", output });
function fixture(responses, visionEnabled = true) {
  const actions = [],
    errors = [],
    requests = [],
    replies = [];
  let frames = 0;
  const client = new OpenAIResponses(
    "synthetic",
    {
      model: "gpt-6.1-sol",
      visionEnabled,
      preferences: "",
      arm() {},
      cancel() {},
      status() {},
      frame: async () =>
        "data:image/jpeg;base64," + (++frames === 1 ? "YQ==" : "Yg=="),
      act: async (steps) => {
        actions.push(steps);
        return "screen changed";
      },
      error: (message) => errors.push(message),
      done: (text) => replies.push(text),
    },
    async (url, opts) => {
      assert.equal(url, "https://api.openai.com/v1/responses");
      assert.equal(opts.redirect, "error");
      assert.equal(opts.headers.Authorization, "Bearer synthetic");
      requests.push(JSON.parse(opts.body));
      return Response.json(responses.shift());
    },
  );
  return { client, actions, errors, requests, replies, frames: () => frames };
}
test("OpenAI Responses uses the visual desktop and preserves call IDs, reasoning items and only the newest screen", async () => {
  const reasoning = {
    type: "reasoning",
    id: "rs_1",
    summary: [],
    encrypted_content: "opaque",
  };
  const f = fixture([completed(reasoning, call), completed(answer)]);
  await f.client.ask("task");
  assert.deepEqual(f.errors, []);
  assert.deepEqual(f.replies, ["Ready"]);
  assert.deepEqual(f.actions, [[{ action: "press", text: "primary+space" }]]);
  assert.equal(f.frames(), 2);
  const [first, next] = f.requests;
  assert.equal(first.model, "gpt-6.1-sol");
  assert.equal(first.store, false);
  assert.equal(first.parallel_tool_calls, false);
  assert.equal(first.tools[0].name, "desktop");
  assert.equal(first.tools[0].strict, false);
  assert(
    !first.tools[0].parameters.properties.steps.items.properties.action.enum.includes(
      "open",
    ),
  );
  assert.equal(first.input[0].content[1].type, "input_image");
  assert.equal(first.input[0].content[0].type, "input_text");
  assert.deepEqual(next.input.slice(1, -1), [
    reasoning,
    call,
    {
      type: "function_call_output",
      call_id: "call_1",
      output: "screen changed",
    },
  ]);
  assert.equal(
    next.input.at(-1).content.at(-1).image_url,
    "data:image/jpeg;base64,Yg==",
  );
  assert(!JSON.stringify(next).includes("YQ=="));
  assert(!JSON.stringify(f.client.history).includes("opaque"));
});
test("vision captures every turn even when consecutive images and actions match", async () => {
  const calls = [1, 2, 3].map((i) =>
    completed({ ...call, call_id: "call_" + i, id: "fc_" + i }),
  );
  const f = fixture([...calls, completed(answer)]);
  await f.client.ask("task");
  assert.deepEqual(f.errors, []);
  assert.equal(f.frames(), 4);
  assert.equal(f.actions.length, 3);
  assert.equal(f.requests.length, 4);
  for (const [i, request] of f.requests.entries()) {
    assert.equal(request.tools[0].parameters.properties.steps.maxItems, 8);
    const images = request.input
      .flatMap((item) => item.content ?? [])
      .filter((item) => item.type === "input_image");
    assert.deepEqual(
      images.map((item) => item.image_url),
      ["data:image/jpeg;base64," + (i === 0 ? "YQ==" : "Yg==")],
    );
  }
});

test("when Vision is off, OpenAI receives only text and cannot dispatch tools", async () => {
  const f = fixture([completed(answer), completed(call)], false);
  await f.client.ask("question");
  await f.client.ask("second");
  assert.equal(f.frames(), 0);
  assert.deepEqual(f.replies, ["Ready"]);
  assert.equal(f.errors.length, 1);
  assert.deepEqual(f.actions, []);
  for (const r of f.requests) {
    assert(!r.tools);
    assert(!JSON.stringify(r).includes("input_image"));
  }
});
test("incomplete, invalid and multiple calls cannot run desktop actions", async () => {
  for (const response of [
    { ...completed(call), status: "incomplete" },
    completed({ ...call, status: "in_progress" }),
    completed({ ...call, call_id: "" }),
    completed({ ...call, name: "other" }),
    completed(call, call),
    completed(
      { type: "message", role: "assistant", content: [{ type: "refusal" }] },
      call,
    ),
  ]) {
    const f = fixture([response]);
    await f.client.ask("test");
    assert.equal(f.errors.length, 1);
    assert.equal(f.actions.length, 0);
  }
});
test("a duplicate Responses call never replays input", async () => {
  const f = fixture([completed(call), completed(call)]);
  await f.client.ask("task");
  assert.equal(f.actions.length, 1);
  assert.match(f.errors[0], /Duplicate/);
});
test("official custom URL is normalized and never enables control hints", () => {
  const config = saveConfig(
    {},
    {
      provider: "custom",
      baseUrl: "https://api.openai.com/v1/",
      model: "gpt-6.1-sol",
      preferences: "",
      shareControls: true,
    },
    {},
    {},
  );
  assert.equal(config.customBaseUrl, "https://api.openai.com/v1");
  assert.equal(config.shareControls, false);
});
