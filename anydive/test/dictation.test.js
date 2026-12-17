const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { Dictation } = require("../app/dictation");
const { Silero } = require("../app/silero");
const prefix = "conversation.item.input_audio_transcription.";
const frame = Buffer.alloc(960);
function fixture(t, model = "gpt-live-transcribe", realtime = false) {
  const sent = [],
    events = [],
    sockets = [];
  class Socket extends EventEmitter {
    constructor(url, options) {
      super();
      assert.equal(
        url,
        "wss://api.openai.com/v1/realtime?" +
          (realtime ? "model=" + model : "intent=transcription"),
      );
      assert.equal(options.headers.Authorization, "Bearer demo");
      sockets.push(this);
    }
    start() {
      this.readyState = 1;
      this.emit("open");
      this.reply("session.updated");
    }
    send(bytes) {
      sent.push(JSON.parse(bytes));
    }
    terminate() {
      this.readyState = 3;
    }
    reply(type, values = {}) {
      this.emit("message", Buffer.from(JSON.stringify({ type, ...values })));
    }
    complete(id, transcript) {
      this.reply("input_audio_buffer.committed", { item_id: id });
      this.reply(prefix + "completed", { item_id: id, transcript });
    }
  }
  const vad = { score: async (b) => b[0] / 255, close() {} };
  const d = new Dictation(
    "demo",
    vad,
    {
      model,
      mergeMs: 0,
      begin: () => events.push("pause"),
      caption: (t) => events.push("caption " + t),
      final: (t) => events.push("final " + t),
      error: (t) => events.push("error " + t),
    },
    Socket,
  );
  t.after(() => d.close());
  const talk = (n = 2, p = 1) => {
    for (let i = 0; i < n; i++) d.process(frame, p);
  };
  const quiet = (n = 13) => talk(n, 0);
  return { d, sent, events, sockets, talk, quiet, ws: sockets[0] };
}
test("local onset interrupts without network, PCM pre-roll, provisional captions, exactly one matched final", (t) => {
  const { ws, sent, events, talk, quiet } = fixture(t);
  quiet(30);
  talk(1);
  assert.deepEqual(events, []);
  talk(1);
  assert.deepEqual(events, ["pause"]);
  assert.deepEqual(sent, []);
  ws.start();
  assert.equal(sent[0].session.audio.input.format.rate, 24000);
  assert.equal(sent[0].session.audio.input.turn_detection, null);
  assert.equal(sent.length, 16);
  assert.equal(sent.at(-1).audio, frame.toString("base64"));
  ws.reply(prefix + "delta", { item_id: "a", delta: "go" });
  quiet(12);
  assert.deepEqual(events, ["pause", "caption go"]);
  assert.equal(sent.at(-1).type, "input_audio_buffer.append");
  quiet(1);
  assert.equal(sent.at(-1).type, "input_audio_buffer.commit");
  ws.reply("input_audio_buffer.committed", { item_id: "a" });
  ws.reply(prefix + "completed", { item_id: "old", transcript: "wrong" });
  ws.complete("a", "go home");
  ws.complete("a", "again");
  assert.deepEqual(events, ["pause", "caption go", "final go home"]);
});
test("exhausted Realtime credits stop the session without showing provider details", (t) => {
  const { ws, events, sockets, d } = fixture(t, "gpt-realtime-2.1", true);
  ws.reply("error", {
    error: {
      type: "insufficient_quota",
      code: "credit_balance_exhausted",
      message: "private billing details",
    },
  });
  assert(d.closed);
  assert.equal(sockets.length, 1);
  assert.deepEqual(events, [
    "error OpenAI API credits are exhausted. Check billing for your Realtime key.",
  ]);
});
test("out-of-order finals are retained, merged in order and delivered once", (t) => {
  const { ws, events, talk, quiet, sockets } = fixture(t);
  ws.start();
  talk();
  quiet();
  talk();
  quiet();
  for (const item_id of ["a", "a", "b"])
    ws.reply("input_audio_buffer.committed", { item_id });
  ws.reply(prefix + "completed", { item_id: "b", transcript: "then two" });
  assert(!events.some((x) => x.startsWith("final")));
  ws.reply(prefix + "completed", { item_id: "a", transcript: "one" });
  ws.complete("a", "duplicate");
  assert.deepEqual(
    events.filter((x) => x.startsWith("final")),
    ["final one then two"],
  );
  assert.equal(sockets.length, 1);
});
test("typing and closing invalidate pending and late audio", async (t) => {
  const { d, ws, events, talk, quiet, sockets } = fixture(t);
  ws.start();
  talk();
  quiet();
  d.invalidate();
  ws.complete("a", "wrong");
  sockets[1].start();
  talk();
  quiet();
  await d.close();
  sockets[1].complete("b", "late");
  assert.deepEqual(events, ["pause", "pause"]);
});
test("queued VAD invalidation, pending-only reconnect and continuous long speech", async (t) => {
  const { d, ws, events, talk, quiet, sent } = fixture(t);
  ws.start();
  d.audio(Buffer.alloc(960, 255));
  d.audio(Buffer.alloc(960, 255));
  d.invalidate();
  await d.serial;
  assert.deepEqual(events, []);
  talk();
  quiet();
  talk();
  quiet();
  ws.complete("a", "first");
  ws.emit("close");
  ws.complete("b", "late");
  sent.length = 0;
  d.connect();
  d.socket.start();
  assert.equal(
    sent.filter((x) => x.type === "input_audio_buffer.commit").length,
    1,
  );
  d.socket.complete("c", "second");
  talk(1510);
  quiet(15);
  d.socket.complete("d", "long");
  d.socket.complete("e", "speech");
  assert.deepEqual(
    events.filter((x) => x.startsWith("final")),
    ["final first second", "final long speech"],
  );
});
test("fast consecutive phrases within the merge window share an ordered turn", async (t) => {
  const { d, ws, events, talk, quiet } = fixture(t);
  d.cb.mergeMs = 40;
  const dispatched = Promise.withResolvers();
  const final = d.cb.final;
  d.cb.final = (...args) => {
    final(...args);
    dispatched.resolve();
  };
  ws.start();
  talk();
  quiet();
  ws.complete("1", "first");
  talk();
  quiet();
  ws.complete("2", "second");
  assert(!events.some((x) => x.startsWith("final")));
  const timer = setTimeout(
    () => dispatched.reject(Error("No final transcript")),
    1500,
  );
  t.after(() => clearTimeout(timer));
  await dispatched.promise;
  assert.equal(events.at(-1), "final first second");
});
test("a spoken stop overrides outstanding commands", (t) => {
  const { ws, events, talk, quiet } = fixture(t);
  ws.start();
  talk();
  quiet();
  talk();
  quiet();
  ws.complete("a", "click");
  ws.complete("b", "停止。");
  assert.equal(events.at(-1), "final 停止。");
});
test("shipped Silero model accepts 24 kHz audio and rejects silence", async (t) => {
  const vad = await Silero.create();
  t.after(() => vad.close());
  let frames = 0;
  for (let i = 0; i < 40; i++) {
    const score = await vad.score(frame);
    if (score !== undefined) {
      assert(score < 0.35);
      frames++;
    }
  }
  assert.equal(frames, 25);
});

test("fresh installs and previous bundled ASR use GPT Realtime 2.1 on OpenAI", () => {
  const { voicePreferences, speechSession } = require("../app/speech-models");
  for (const config of [
    {},
    { speechModel: "impostor" },
    { qwen: true, realtimeSpeech: false, speechModel: "gpt-live-transcribe" },
  ]) {
    assert.deepEqual(voicePreferences(config), {
      realtimeSpeech: true,
      speechModel: "gpt-realtime-2.1",
    });
  }
  assert.equal(
    speechSession().url,
    "wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1",
  );
  assert.equal(speechSession().update.session.type, "realtime");
  assert.deepEqual(
    voicePreferences({
      realtimeSpeech: false,
      speechModel: "gpt-4o-transcribe",
    }),
    { realtimeSpeech: false, speechModel: "gpt-4o-transcribe" },
  );
});
test("transcription selection is isolated per connection", (t) => {
  for (const model of [
    "gpt-live-transcribe",
    "gpt-4o-mini-transcribe",
    "gpt-4o-transcribe",
    "gpt-realtime-whisper",
  ]) {
    const { sent, ws } = fixture(t, model);
    ws.start();
    assert.equal(sent[0].session.type, "transcription");
    assert.equal(sent[0].session.audio.input.transcription.model, model);
  }
});
function utterance(t, model = "gpt-realtime") {
  const f = fixture(t, model, true);
  const { ws, sent, talk, quiet } = f;
  ws.start();
  talk();
  quiet();
  assert.equal(sent[0].session.type, "realtime");
  assert.equal(sent[0].session.audio.input.turn_detection, null);
  assert.deepEqual(sent[0].session.tools, []);
  assert.equal(sent.at(-1).type, "input_audio_buffer.commit");
  ws.reply("input_audio_buffer.committed", { item_id: "item" });
  const request = sent.at(-1);
  assert.equal(request.type, "response.create");
  assert.equal(request.response.conversation, "none");
  assert.deepEqual(request.response.input, [
    { type: "item_reference", id: "item" },
  ]);
  assert.equal(request.response.tool_choice, "none");
  const response = { id: "r", metadata: request.response.metadata };
  ws.reply("response.created", { response });
  const done = (text, overrides = {}) =>
    ws.reply("response.done", {
      response: {
        ...response,
        status: "completed",
        output: [
          {
            type: "message",
            role: "assistant",
            content: [{ type: "text", text }],
          },
        ],
        ...overrides,
      },
    });
  return { ...f, done };
}
test("Realtime isolates each spoken turn and dispatches only one matched final transcript", (t) => {
  for (const model of [
    "gpt-realtime",
    "gpt-realtime-mini",
    "gpt-realtime-2.1",
    "gpt-realtime-2.1-mini",
  ]) {
    const { ws, sent, events, done } = utterance(t, model);
    ws.reply("response.output_text.delta", {
      response_id: "r",
      delta: "<transcript>打开",
    });
    done("<transcript>late</transcript>", { id: "old" });
    done("<transcript>wrong</transcript>", { metadata: { utterance: "old" } });
    assert.deepEqual(events, ["pause", "caption 打开"]);
    done("<transcript>打开日历</transcript>");
    done("<transcript>repeat</transcript>");
    assert.deepEqual(events, ["pause", "caption 打开", "final 打开日历"]);
    assert.deepEqual(sent.at(-1), {
      type: "conversation.item.delete",
      item_id: "item",
    });
  }
});
test("Realtime rejects answers, tool calls, truncated output and replies after interruption", (t) => {
  for (const [text, override] of [
    ["Sure, I will click.", {}],
    ["<transcript>bad</transcript>", { status: "incomplete" }],
    ["", { output: [{ type: "function_call", name: "desktop" }] }],
    ["<transcript></transcript>", {}],
  ]) {
    const { events, done } = utterance(t);
    done(text, override);
    assert(!events.some((e) => e.startsWith("final")));
  }
  const { d, events, done } = utterance(t);
  d.invalidate();
  done("<transcript>cancelled</transcript>");
  assert.deepEqual(events, ["pause"]);
});
test("Realtime emits segmented captions during speech, accepts reversed replies and never executes partials", (t) => {
  const { d, ws, events, talk, quiet, sent } = fixture(
    t,
    "gpt-realtime-2.1",
    true,
  );
  ws.start();
  talk(153);
  const commit = (item_id) =>
    ws.reply("input_audio_buffer.committed", { item_id });
  const response = (name) => ({
    id: "r" + name,
    metadata: { utterance: name },
  });
  const finish = (name, value) =>
    ws.reply("response.done", {
      response: {
        ...response(name),
        status: "completed",
        output: [
          {
            type: "message",
            role: "assistant",
            content: [
              {
                type: "output_text",
                text: "<transcript>" + value + "</transcript>",
              },
            ],
          },
        ],
      },
    });
  commit("A");
  ws.reply("response.created", { response: response("A") });
  ws.reply("response.output_text.delta", {
    response_id: "rA",
    delta: "<transcript>打开",
  });
  assert.equal(d.active, true);
  assert.equal(events.at(-1), "caption 打开");
  talk(30);
  quiet(15);
  commit("B");
  ws.reply("response.created", { response: response("B") });
  finish("B", "日历");
  assert(!events.some((x) => x.startsWith("final")));
  finish("A", "打开");
  assert.equal(events.at(-1), "final 打开 日历");
  assert.equal(
    sent.filter((x) => x.type === "input_audio_buffer.append").length,
    198,
  );
  assert.equal(
    sent.filter((x) => x.type === "conversation.item.delete").length,
    2,
  );
});
test("adaptive silence, backpressure and late events never duplicate a submitted phrase", (t) => {
  const { d, ws, talk, quiet, sent, events } = fixture(t);
  ws.start();
  ws.bufferedAmount = 300000;
  talk(60);
  quiet(8);
  assert(d.active);
  quiet(1);
  assert(!d.active);
  assert.equal(sent.length, 1);
  ws.bufferedAmount = 0;
  d.pump();
  ws.complete("turn", "hello");
  ws.emit("close");
  d.connect();
  d.socket.start();
  ws.complete("late", "wrong");
  assert.deepEqual(
    events.filter((x) => x.startsWith("final")),
    ["final hello"],
  );
  assert.equal(
    sent.filter((x) => x.type === "input_audio_buffer.commit").length,
    1,
  );
});
test("Windows narration keeps model output out of the command line", () => {
  let args, input;
  const n = new (require("../app/narrator").Narrator)((path, argv, options) => {
    assert.match(path, /powershell\.exe$/i);
    assert(options.windowsHide);
    args = argv;
    const child = new EventEmitter();
    child.stdin = new EventEmitter();
    child.stdin.end = (t) => (input = t);
    return child;
  }, "win32");
  n.say("你好 ' \" & test");
  assert.equal(input, "你好 ' \" & test");
  assert(!args.join(" ").includes("你好"));
});

test("local narration is opt-in, uses stdin and later interruptions release the current process", () => {
  const { Narrator } = require("../app/narrator");
  const children = [];
  const n = new Narrator((path, args) => {
    assert.equal(path, "/usr/bin/say");
    assert.deepEqual(args, []);
    const child = new EventEmitter();
    child.stdin = new EventEmitter();
    child.stdin.end = (t) => (child.text = t);
    child.exitCode = null;
    child.kill = () => (child.stopped = true);
    children.push(child);
    return child;
  });
  assert.equal(children.length, 0);
  n.say("[[slnc 3000]] test");
  assert(!children[0].text.includes("[["));
  n.say("next");
  assert(children[0].stopped);
  children[0].emit("exit");
  n.stop();
  assert(children[1].stopped);
});
