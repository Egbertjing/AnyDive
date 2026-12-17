"use strict";
const $ = (id) => document.getElementById(id);
const sock = new WebSocket(
  (location.protocol === "https:" ? "wss" : "ws") +
    "://" +
    location.host +
    "/ws",
);
const text = $("text"),
  feed = $("feed"),
  mic = $("voice");
const fields = ["vision", "realtime", "transcription"];
let textOnly = false;
$("models").onclick = () => $("choices").showModal();
$("choices").oncancel = (ev) => ev.preventDefault();
$("apply").onclick = () => {
  textOnly = $("mute").checked;
  mic.hidden = textOnly;
  $("privacy").textContent = textOnly
    ? "仅文字 · 指令、屏幕帧将发送至 OpenAI"
    : "指令、屏幕帧及开启语音后的麦克风音频将发送至 OpenAI";
  text.placeholder = textOnly ? "输入指令…" : "输入指令，或点击麦克风说话…";
  send("models", { models: Object.fromEntries(fields.map(k => [k, $(k).value])) });
  $("choices").close();
  enable();
};
$("retry").onclick = () => location.reload();
const duplex = $("duplex");
duplex.checked = false;
duplex.onchange = () => {
  $("stats").hidden = !duplex.checked;
  $("stats").textContent = "提前规划可能增加 API 费用，改口可中断当前任务";
};
duplex.onchange();
let online = false,
  busy = false,
  recording = null,
  currentURL,
  voiceRev = 0;
const send = (kind, more = {}) => {
  if (sock.readyState === 1) sock.send(JSON.stringify({ kind, ...more }));
};
const icon = (name) => '<svg><use href="#' + name + '"/></svg>';
const el = (tag, css, content) => {
  const node = document.createElement(tag);
  node.className = css;
  node.textContent = content;
  return node;
};
function enable() {
  $("send").disabled = !online || !text.value.trim();
  mic.disabled = !online || textOnly;
  $("models").disabled = !online || busy || !!recording || !$("vision").length;
  duplex.disabled = busy || !!recording;
  $("stop").disabled = !busy && !recording;
  document
    .querySelectorAll("#examples button")
    .forEach((b) => (b.disabled = !online));
}
function status(label, state) {
  busy = ["think", "listen"].includes(state);
  $("status").textContent = label;
  $("led").className = state;
  enable();
}
function add(node) {
  $("intro").hidden = true;
  feed.append(node);
  $("flow").scrollTop = $("flow").scrollHeight;
}
function entry(name, label, ms, css = "") {
  const div = el("div", "entry " + css, "");
  div.innerHTML = icon(name);
  div.append(
    el("span", "", label),
    el(
      "time",
      "",
      (css === "result" ? "总计 " : "决策 ") + (ms / 1000).toFixed(2) + " s",
    ),
  );
  add(div);
}
function task(value) {
  if (!online || !value.trim()) return;
  if (!duplex.checked) cancelMic();
  text.value = "";
  send("task", { text: value.trim(), duplex: duplex.checked });
  status("正在接收指令", "think");
}
const examples = [
  "打开浏览器，访问 example.com",
  "看看手机里都有哪些应用",
  "帮我读一下当前屏幕上的内容",
];
function action(ev) {
  let v = ev.value;
  if (ev.cmd === "tap") {
    const t = $("touch");
    t.style.left = (100 * v[0]) / 432 + "%";
    t.style.top = (100 * v[1]) / 960 + "%";
    t.className = "";
    void t.offsetWidth;
    t.className = "hit";
  }
  const names = {
    home: "回到桌面",
    recents: "打开最近任务",
    enter: "按下回车",
    backspace: "退格",
    select_all: "全选当前文本框内容",
    hold: "长按 (" + v?.[0] + ", " + v?.[1] + ")",
    tap: "点击  (" + v?.[0] + ", " + v?.[1] + ")",
    swipe:
      typeof v === "string"
        ? "向" + { up: "上", down: "下", left: "左", right: "右" }[v] + "滑动"
        : "滑动到 (" + v?.[2] + ", " + v?.[3] + ")",
    type: "输入 " + v,
    back: "返回上一页",
  };
  entry("tap", names[ev.cmd], ev.ms);
}
sock.onmessage = ({ data }) => {
  if (data instanceof Blob) {
    if (currentURL) URL.revokeObjectURL(currentURL);
    currentURL = URL.createObjectURL(data);
    $("phone").src = currentURL;
    return;
  }
  const ev = JSON.parse(data);
  switch (ev.kind) {
    case "hello":
      if (ev.models) {
        for (const key of fields) {
          $(key).replaceChildren(...ev.models[key].map(id => new Option(id, id)));
        }
      }
      duplex.parentElement.hidden = !ev.supports_duplex;
      duplex.checked =
        !!ev.supports_duplex &&
        new URLSearchParams(location.search).get("duplex") === "1";
      duplex.onchange();
      $("link").textContent = "设备已连接";
      $("link").className = "ok";
      for (const hint of examples) {
        const b = el("button", "", "");
        b.innerHTML = icon("spark") + hint + icon("go");
        b.onclick = () => task(hint);
        $("examples").append(b);
      }
      enable();
      break;
    case "video":
      online = ev.online;
      $("live").textContent = online ? "LIVE" : "WAIT";
      $("live").parentElement.classList.toggle("on", online);
      if (!busy)
        status(online ? "准备就绪" : "正在连接画面", online ? "ready" : "wait");
      enable();
      break;
    case "duplex":
      $("stats").hidden = !duplex.checked;
      $("stats").textContent =
        "请求 " +
        ev.requests +
        " 次　重叠 " +
        ev.overlaps +
        " 次　预取复用 " +
        ev.promoted +
        " / " +
        ev.prefetched;
      break;
    case "frame":
      $("wave").textContent = "实时语音 · 已传 " + ev.count + " 帧";
      break;
    case "disconnected":
      cancelMic();
      status(ev.text, "error");
      break;
    case "status":
      if (ev.state === "error") add(el("div", "notice", ev.text));
      status(ev.text, ev.state);
      break;
    case "user":
      duplex.onchange();
      $("caption").hidden = true;
      add(el("div", "user", ev.text));
      break;
    case "partial":
      $("caption").textContent = ev.text;
      $("caption").hidden = !ev.text;
      break;
    case "action":
      action(ev);
      status("等待画面反馈", "think");
      break;
    case "notice":
      add(el("div", "notice", ev.text));
      break;
    case "result":
      entry(
        ev.state === "done" ? "check" : "spark",
        ev.text,
        ev.total,
        "result",
      );
      status(ev.state === "done" ? "执行完成" : "等待补充指令", ev.state);
      break;
  }
};
sock.onclose = () => {
  $("choices").close();
  $("offline").hidden = false;
  cancelMic();
  online = false;
  $("live").textContent = "OFF";
  $("live").parentElement.classList.remove("on");
  $("link").textContent = "已断开";
  $("link").className = "";
  status("连接已断开，请关闭其他会话后刷新", "error");
};
function cancelMic() {
  voiceRev++;
  if (recording) {
    recording.stream.getTracks().forEach((t) => t.stop());
    recording.ctx.close();
    recording = null;
  }
  mic.classList.remove("recording");
  mic.querySelector("span").textContent = "语音";
  $("wave").hidden = true;
  $("caption").hidden = true;
  enable();
}
function stop() {
  cancelMic();
  send("stop");
  status("正在停止", "stop");
}
$("stop").onclick = stop;
$("reset").onclick = () => {
  cancelMic();
  send("reset");
  duplex.onchange();
  feed.replaceChildren();
  $("intro").hidden = false;
  text.value = "";
  status(online ? "准备就绪" : "等待连接", "ready");
};
$("composer").onsubmit = (e) => {
  e.preventDefault();
  task(text.value);
};
text.oninput = enable;
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    stop();
  }
  if (e.target === text && e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    task(text.value);
  }
});
mic.onclick = async () => {
  if (textOnly || !online) return;
  if (recording) {
    stop();
    return;
  }
  const id = ++voiceRev;
  if (busy && !duplex.checked) send("stop");
  status("正在打开麦克风", "listen");
  let stream, ctx;
  try {
    if (!navigator.mediaDevices) throw new Error("microphone unavailable");
    ctx = new AudioContext({ sampleRate: 24000 });
    if (ctx.sampleRate !== 24000) throw new Error("sample rate");
    await ctx.resume();
    let pcm;
    try {
      await Promise.race([
        ctx.audioWorklet.addModule("pcm.js"),
        new Promise((_, reject) => setTimeout(reject, 1200)),
      ]);
      pcm = new AudioWorkletNode(ctx, "pcm");
    } catch {
      pcm = ctx.createScriptProcessor(2048, 1, 1);
    }
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        noiseSuppression: false,
        echoCancellation: false,
        autoGainControl: false,
      },
    });
    if (id !== voiceRev) {
      stream.getTracks().forEach((t) => t.stop());
      ctx.close();
      return;
    }
    const source = ctx.createMediaStreamSource(stream);
    recording = { ctx, stream };
    stream.getAudioTracks()[0].onended = () => {
      if (id === voiceRev) stop();
    };
    $("wave").textContent = "连接实时会话…";
    mic.classList.add("recording");
    mic.querySelector("span").textContent = "结束";
    $("wave").hidden = false;
    status("正在连接实时语音", "listen");
    send("voice", { duplex: duplex.checked });
    const upload = (data) => {
      if (id !== voiceRev || !recording || sock.readyState !== 1) return;
      if (sock.bufferedAmount > 48000) {
        stop();
        return;
      }
      sock.send(data);
    };
    if (pcm.port) pcm.port.onmessage = (e) => upload(e.data);
    else {
      let batch = new Int16Array(960),
        index = 0;
      pcm.onaudioprocess = (e) => {
        for (const v of e.inputBuffer.getChannelData(0)) {
          batch[index++] = Math.max(-32768, Math.min(32767, v * 32768));
          if (index === batch.length) {
            upload(batch.buffer);
            index = 0;
          }
        }
      };
    }
    recording.node = pcm;
    source.connect(pcm);
    pcm.connect(ctx.destination);
  } catch (err) {
    stream?.getTracks().forEach((t) => t.stop());
    ctx?.close();
    if (id === voiceRev) {
      if (recording) send("stop");
      cancelMic();
      status("麦克风不可用，请使用 localhost 并授权", "error");
    }
  }
};
enable();

const phone = $("phone");
let gesture;
function point(e) {
  const r = phone.getBoundingClientRect();
  const clamp = (v, n) => Math.max(0, Math.min(n - 1, Math.floor(v * n)));
  return [
    clamp((e.clientX - r.left) / r.width, 432),
    clamp((e.clientY - r.top) / r.height, 960),
  ];
}
phone.onpointerdown = (e) => {
  if (!online || !e.isPrimary || e.button !== 0) return;
  e.preventDefault();
  stop();
  phone.setPointerCapture(e.pointerId);
  gesture = { xy: point(e), ts: e.timeStamp, id: e.pointerId };
};
phone.onpointercancel = () => {
  gesture = null;
};
phone.onpointerup = (e) => {
  if (!gesture || gesture.id !== e.pointerId) return;
  const [x, y] = gesture.xy,
    [a, b] = point(e),
    dt = Math.round(e.timeStamp - gesture.ts);
  gesture = null;
  const line =
    Math.hypot(x - a, y - b) < 9
      ? [dt >= 500 ? "hold" : "tap", x, y]
      : ["swipe", x, y, a, b, Math.max(80, Math.min(1500, dt))];
  send("manual", { line: line.join(" ") });
};
phone.oncontextmenu = (e) => e.preventDefault();
