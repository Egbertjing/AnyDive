const ChatCompletions = require("./chat-completions");
const { maxSteps, validate } = require("./commands");
const { normalize } = require("./applications");
const { readMessage } = require("./chat-stream");
const model = "deepseek-flash";
const endpoint = "https://api.deepseek.com/chat/completions";

class DeepSeekVision extends ChatCompletions {
  static label = "DeepSeek";
  static visualDesktop = require("./vision-desktop");
  static endpoint = endpoint;
  static stream = true;
  options() {
    return { thinking: { type: "disabled" } };
  }
}

const fields = {
  open: ["text", "document"],
  create_text: ["text"],
  press: ["text"],
  type: ["text"],
  click: ["text"],
  scroll: ["dy"],
  wait: [],
};
const instructions = `Translate natural language into a JSON desktop action plan for a local executor on ${process.platform}. Your output is a proposed plan. The executor handles local permissions and review after planning.
For action requests always plan all feasible requested steps. Application launch and file operations are native APIs independent of screen state. Paths are automatically generated. Never guess recipients, controls or input focus, or run scripts. For questions or a required clarification only, return {"answer":"..."} in the user's language.
For actions return {"targets":[],"steps":[]}. First enumerate ALL explicitly requested launch targets in order as strings in targets, preserving the user's spelling and language. Include repeated launches. If no launches are requested use [].
Then plan the ENTIRE task in one ordered batch of 1 to ${maxSteps} steps. Emit one open step per launch target. Do not omit later steps. Use only these shapes:
{"action":"open","text":"exact application display name","document":false} opens an application. Set document to true to pass the latest new file from this batch. Never use paths or URLs for applications.
{"action":"create_text","text":"literal full file contents"} creates a new plain text file.
{"action":"click","text":"exact visible control label given by user"}
{"action":"type","text":"literal text"}
{"action":"press","text":"primary+space"} sends one key with optional primary, meta, ctrl, alt, shift modifiers joined by +. Use enter, escape, space, tab or left/right/up/down for special keys.
{"action":"scroll","dy":integer from -3000 to 3000}
{"action":"wait"}`;

class PlanError extends Error {}
function decode(message) {
  let args;
  try {
    args = JSON.parse(message?.content);
  } catch {
    throw new PlanError("Expected a JSON object.");
  }
  if (
    typeof args?.answer === "string" &&
    args.answer.trim() &&
    Object.keys(args).length === 1
  )
    return { answer: args.answer };
  if (
    !Array.isArray(args?.steps) ||
    !Array.isArray(args.targets) ||
    Object.keys(args).length !== 2 ||
    !args.steps.length ||
    args.steps.length > maxSteps
  )
    throw new PlanError("Expected targets and one complete batch of steps.");
  for (const s of args.steps) {
    if (
      typeof s?.action !== "string" ||
      !Object.hasOwn(fields, s.action) ||
      Object.keys(s).some(
        (k) => k !== "action" && !fields[s.action].includes(k),
      ) ||
      (s.action === "click" &&
        (typeof s.text !== "string" || !s.text.trim() || s.text.length > 96))
    )
      throw new PlanError("Use only the exact fields shown for each action.");
  }
  const launches = args.steps.filter((s) => s.action === "open");
  if (
    launches.length !== args.targets.length ||
    launches.some(
      (s, i) =>
        !normalize(s.text) || normalize(s.text) !== normalize(args.targets[i]),
    )
  )
    throw new PlanError(
      "The open steps must cover every launch target in order.",
    );
  try {
    return { steps: validate(args.steps) };
  } catch (error) {
    if (["Invalid text", "Unsupported shortcut"].includes(error.message))
      throw new PlanError(
        error.message +
          ". Use a non-empty text string and one supported chord per press.",
      );
    throw error;
  }
}
async function query(key, text, signal, request = fetch) {
  if (!key) throw Error("DeepSeek API key required.");
  const timeout = AbortSignal.any([signal, AbortSignal.timeout(45000)]);
  const metrics = {
    headers: 0,
    body: 0,
    validation: 0,
    review: 0,
    requests: 0,
  };
  let correction = "";
  for (;;) {
    timeout.throwIfAborted();
    const start = performance.now();
    metrics.requests++;
    const response = await request(endpoint, {
      method: "POST",
      signal: timeout,
      redirect: "error",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + key,
      },
      body: JSON.stringify({
        model,
        thinking: { type: "disabled" },
        stream: true,
        max_tokens: 2048,
        temperature: 0,
        response_format: { type: "json_object" },
        messages: [
          { role: "system", content: instructions + correction },
          { role: "user", content: text },
        ],
      }),
    });
    const headers = performance.now();
    metrics.headers += headers - start;
    if (!response.ok) throw Error("DeepSeek HTTP " + response.status);
    const message = await readMessage(response, timeout, undefined, "DeepSeek");
    timeout.throwIfAborted();
    const complete = performance.now();
    metrics.body += complete - headers;
    try {
      return { ...decode(message), metrics };
    } catch (error) {
      if (correction || !(error instanceof PlanError)) throw error;
      correction = "\nPrevious plan rejected. " + error.message;
    } finally {
      metrics.validation += performance.now() - complete;
    }
  }
}

class DeepSeek {
  constructor(key, callbacks, request = fetch) {
    this.request = request;
    this.key = key;
    Object.assign(this, callbacks);
  }
  async ask(text) {
    this.turn?.abort();
    const { signal } = (this.turn = new AbortController());
    this.arm();
    this.status(this.translate?.("Thinking…") ?? "Thinking…");
    const { answer, steps, metrics } = await query(
      this.key,
      text,
      signal,
      this.request,
    );
    if (signal.aborted) return;
    if (answer) return this.done(answer);
    const start = performance.now();
    const feedback = await this.act(steps, false, metrics);
    if (signal.aborted) return;
    const tr = this.translate ?? ((s) => s);
    const local =
      performance.now() - start - metrics.review + metrics.validation;
    const times = [
      ["Response headers", metrics.headers],
      ["Response body", metrics.body],
      ["Local", local],
    ];
    if (metrics.review) times.push(["Review", metrics.review]);
    this.done(
      [
        feedback || tr("Done"),
        times.map(([k, v]) => tr(k) + " " + Math.round(v) + " ms").join(" · "),
      ].join("\n"),
    );
  }
  interrupt() {
    this.turn?.abort();
    this.cancel();
  }
  close() {
    this.turn?.abort();
    this.key = null;
  }
  fail(message) {
    if (!this.turn?.signal.aborted) this.error(message);
  }
}
module.exports = { DeepSeek, DeepSeekVision, query, model };
