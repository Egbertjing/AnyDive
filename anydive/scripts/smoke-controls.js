const { BrowserWindow, ipcMain, nativeImage } = require("electron");
const assert = require("node:assert/strict");
const { setTimeout: wait } = require("node:timers/promises");
const { approve, patchMatches, reviewing } = require("../app/controls/review");

module.exports = async function checkControls(bar) {
  const step = { action: "click", x: 500, y: 500 };
  const image = (value) =>
    nativeImage
      .createFromBitmap(Buffer.alloc(320 * 140 * 4, value), {
        width: 320,
        height: 140,
      })
      .toDataURL();
  const frame = image(255);
  const { thumbnail, diffScore } = require("../app/freefall/change");
  const white = thumbnail(nativeImage, frame);
  assert.equal(white.length, 96 * 60);
  assert.equal(diffScore(white, thumbnail(nativeImage, image(0))), 255);
  assert.equal(patchMatches(frame, frame, step), true);
  assert.equal(patchMatches(frame, image(0), step), false);
  assert.equal(patchMatches("", "", step), false);
  const request = { frame, step, item: { name: "Test button" } };
  for (const allow of [false, true]) {
    const controller = new AbortController();
    const approval = approve(
      { ...request, signal: controller.signal },
      (text) => text,
    );
    try {
      let panel;
      for (let i = 0; i < 120; i++) {
        panel = BrowserWindow.getAllWindows().find(
          (win) =>
            win.webContents.getURL().endsWith("/review.html") &&
            win.isVisible(),
        );
        if (panel) break;
        await wait(25);
      }
      assert(panel, "Approval panel did not appear");
      assert.equal(
        await panel.webContents.executeJavaScript(
          '!!(document.getElementById("preview").naturalWidth && document.getElementById("details").textContent.includes("Test button") && !window.anydive)',
        ),
        true,
      );
      assert.equal(
        await approve(
          { ...request, signal: controller.signal },
          (text) => text,
        ),
        false,
      );
      await panel.webContents.executeJavaScript(
        'document.getElementById("allow").click()',
      );
      ipcMain.emit(
        "anydive:review",
        { sender: bar.webContents, senderFrame: bar.webContents.mainFrame },
        true,
      );
      await wait(30);
      assert(reviewing());
      if (allow) {
        ipcMain.emit(
          "anydive:review",
          {
            sender: panel.webContents,
            senderFrame: panel.webContents.mainFrame,
          },
          true,
        );
      } else controller.abort();
      assert.equal(await approval, allow);
      assert.equal(reviewing(), false);
    } finally {
      controller.abort();
    }
  }
  console.log("Action review isolation, approval and cancellation passed");
};
