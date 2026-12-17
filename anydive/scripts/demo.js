const { local } = require("../app/commands");
const { plan } = require("../app/freefall/plan");
const { translate } = require("../app/i18n");
const input = process.argv.slice(2).join(" ");
const tr = (text, values) => translate("zh-Hans", text, values);
try {
  const steps = input
    ? [local(input)]
    : [
        { action: "open", text: "documents" },
        { action: "click", x: 450, y: 350 },
        { action: "type", text: "Hello AnyDive" },
        { action: "press", text: "primary+enter" },
      ];
  if (!steps[0]) throw Error("未匹配本地指令，演示不会调用模型。");
  console.log(plan(steps, { local: !!input, dryRun: true, tr }).message);
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
