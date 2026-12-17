const { randomUUID } = require("node:crypto");
const { normalizeBaseUrl } = require("../gateway-url");
const { readMessage } = require("../chat-stream");
const { parse, tool, verbs, desktopFunction } = require("../pilot/dsl");
const command = new RegExp("^(?:" + verbs.join("|") + ")(?:\\s|$)", "m");

// A chat reply can contain several predicted turns and a closing sentence.
// Only the first turn has a matching screenshot. Check every command group
// before accepting it, and keep predictions out of the execution history.
function currentTurn(text) {
  const rows = text.split(/\r?\n/);
  const boundary = (line) =>
    /^(?:observe|inspect|display)(?: |$)/.test(line.trim());
  const end = rows.findIndex(boundary) + 1;
  if (!end || end === rows.length || rows.length > 16) return { input: text };
  const input = rows.slice(0, end).join("\n");
  try {
    parse(input);
    let start = end;
    for (let i = end; i < rows.length; i++) {
      if (
        i === rows.length - 1 &&
        start === i &&
        !command.test(rows[i].trim()) &&
        /^\p{L}[^<>\r\n]+[。！？.!?]$/u.test(rows[i].trim())
      )
        break;
      if (!rows[i].trim()) return { input: text };
      if (!boundary(rows[i]) && i < rows.length - 1) continue;
      parse(rows.slice(start, i + 1).join("\n"));
      start = i + 1;
    }
  } catch {
    // Let Pilot reject the original reply and request a correction.
    return { input: text };
  }
  return { input, discarded: rows.slice(end).join("\n") };
}

function output(message, question, tools) {
  const invalid = () => {
    throw Error("Invalid response from custom gateway.");
  };
  const calls = message?.tool_calls;
  let text = message?.content,
    id;
  if (calls?.length) {
    const [call] = calls;
    if (
      !tools ||
      calls.length !== 1 ||
      call?.type !== "function" ||
      typeof call.id !== "string" ||
      !call.id.trim() ||
      call.function?.name !== "desktop" ||
      typeof call.function.arguments !== "string"
    )
      invalid();
    let args;
    try {
      args = JSON.parse(call.function.arguments);
    } catch {
      invalid();
    }
    if (typeof args?.commands !== "string" || Object.keys(args).length !== 1)
      invalid();
    text = args.commands;
    id = call.id;
  }
  if (typeof text !== "string" || !text.trim() || text.length > 16000)
    invalid();
  text = text.trim();
  if (question || (!id && tools && !command.test(text)))
    return { type: "message", content: [{ type: "output_text", text }] };
  return {
    type: "custom_tool_call",
    name: "desktop",
    call_id: id || randomUUID(),
    ...currentTurn(text),
  };
}

// Chat endpoints don't implement Responses checkpoints or grammar tools.
// Send only the current frame, bounded history and receipts. Validate complete
// batches with Pilot before input, even if the server streams its reply.
class ChatTransport {
  constructor(base, key, request = fetch) {
    this.url = normalizeBaseUrl(base) + "/chat/completions";
    this.key = key;
    this.request = request;
  }
  warm() {}
  close() {}
  async send(base, _input, checkpoint, signal, times) {
    const question = base.tool_choice === "none";
    const history = checkpoint().map(({ role, content }) => ({
      role,
      content:
        typeof content === "string"
          ? content
          : content.map((p) =>
              p.type === "input_image"
                ? { type: "image_url", image_url: { url: p.image_url } }
                : { type: "text", text: p.text },
            ),
    }));
    const limit = AbortSignal.any([signal, AbortSignal.timeout(90000)]);
    const start = performance.now();
    const send = (tools) => {
      limit.throwIfAborted();
      const format = question
        ? ""
        : tools
          ? "\nCall desktop once for the next batch only. Answer directly when verified."
          : "\n" +
            tool.description +
            '\nReply only with command lines. No Markdown or commentary. Send done "answer" alone for a verified result.';
      const rules = question
        ? ""
        : " Verify the requested app is visible and focused before searching or typing. Stop after switching apps or searching. A new screenshot follows automatically. End immediately at the first observe, inspect or display. Never predict later actions or repeat completed actions.";
      return this.request(this.url, {
        method: "POST",
        redirect: "error",
        signal: limit,
        headers: {
          "Content-Type": "application/json",
          ...(this.key ? { Authorization: "Bearer " + this.key } : {}),
        },
        body: JSON.stringify({
          model: base.model,
          messages: [
            { role: "system", content: base.instructions + format + rules },
            ...history,
          ],
          ...(tools && {
            tools: [{ type: "function", function: desktopFunction }],
            parallel_tool_calls: false,
          }),
        }),
      });
    };
    let tools = !question && !this.textOnly;
    let res = await send(tools);
    if (tools && [400, 422].includes(res.status)) {
      const detail = await res.json().catch(() => null);
      if (
        /tool|function.call|strict|json.schema/i.test(
          [detail?.error?.param, detail?.error?.message, detail?.detail].join(
            " ",
          ),
        )
      ) {
        tools = false;
        res = await send(false);
        if (res.ok) this.textOnly = true;
      }
    }
    if (!res.ok)
      throw Error(
        "Custom gateway returned " +
          res.status +
          ". Check your model and connection.",
      );
    let usage;
    const message = await readMessage(
      res,
      limit,
      null,
      "custom gateway",
      (value) => (usage = value),
    );
    limit.throwIfAborted();
    times.network = performance.now() - start;
    if (
      ![
        usage?.total_tokens,
        usage?.prompt_tokens,
        usage?.completion_tokens,
      ].every((n) => Number.isSafeInteger(n) && n >= 0)
    )
      usage = undefined;
    return {
      status: "completed",
      usage: {
        total_tokens: usage?.total_tokens,
        input_tokens: usage?.prompt_tokens,
        output_tokens: usage?.completion_tokens,
      },
      output: [output(message, question, tools)],
    };
  }
}
module.exports = { ChatTransport };
