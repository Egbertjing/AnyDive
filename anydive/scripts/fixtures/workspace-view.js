const byId = (id) => document.getElementById(id);
for (const button of document.querySelectorAll("[data-page]")) {
  button.onclick = () => {
    for (const page of document.querySelectorAll("section"))
      page.hidden = page.id !== button.dataset.page;
    for (const tab of document.querySelectorAll("nav button")) {
      if (tab.dataset.page === button.dataset.page)
        tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    }
    if (button.dataset.page === "handoff") byId("editor").focus();
  };
}
const editor = byId("editor"),
  receipt = byId("receipt");
function saved(value) {
  byId("save").disabled = value || !editor.value.trim();
  receipt.textContent = value ? "✓ Saved and verified" : "";
}
editor.oninput = () => saved(false);
byId("save").onclick = async () => {
  byId("save").disabled = true;
  editor.readOnly = true;
  try {
    receipt.title = await fixture.save(editor.value);
    saved(true);
  } catch {
    saved(false);
    receipt.textContent = "Could not verify file. Try again.";
  } finally {
    editor.readOnly = false;
  }
};
