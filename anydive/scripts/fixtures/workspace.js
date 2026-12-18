const { BrowserWindow, ipcMain, app, screen } = require("electron");
const path = require("node:path");
const { createText } = require("../../app/documents");

async function openTestWindow() {
  let win;
  function validate(event) {
    if (
      !win ||
      win.isDestroyed() ||
      event.sender !== win.webContents ||
      event.senderFrame !== win.webContents.mainFrame
    )
      throw Error("Unavailable");
  }
  ipcMain.handle("fixture:save", async (event, text) => {
    validate(event);
    if (
      typeof text !== "string" ||
      !text.trim() ||
      text.length > 16000 ||
      text.includes("\0")
    )
      throw Error("Invalid handoff.");
    const saved = await createText(
      path.join(app.getPath("temp"), "test-output"),
      text,
    );
    validate(event);

    return path.basename(saved);
  });
  const area = screen.getPrimaryDisplay().workArea;
  const width = Math.min(1240, area.width),
    height = Math.min(816, area.height - 88);
  win = new BrowserWindow({
    title: "Test workspace",
    width,
    height,
    x: area.x + Math.round((area.width - width) / 2),
    y: area.y + Math.max(84, Math.floor((area.height - height) / 2)),
    minWidth: 700,
    minHeight: 460,
    autoHideMenuBar: true,
    show: false,
    backgroundColor: "#f6f7fb",
    webPreferences: {
      sandbox: true,
      contextIsolation: true,
      preload: path.join(__dirname, "workspace-preload.js"),
    },
  });
  win.setMenu(null);
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (event) => event.preventDefault());
  await win.loadFile(path.join(__dirname, "workspace.html"));
  win.show();
  return win;
}
module.exports = { openTestWindow };
