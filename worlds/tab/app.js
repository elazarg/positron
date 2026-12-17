"use strict";

const byId = id => document.getElementById(id);
const draft = byId("draft");
const save = byId("save");
const resources = [byId("browser"), byId("session")];
const browser = "Browser storage";
let operator, status, last, busy = false;

function feedback(message, error = false) {
  byId("feedback").textContent = message;
  byId("feedback").classList.toggle("error", error);
}

function updateDraft() {
  const text = draft.value;
  const words = text.match(/\S+/gu)?.length ?? 0;
  byId("count").textContent = words + (words === 1 ? " word" : " words");
  const bytes = new TextEncoder().encode(text).length;
  byId("ram").textContent = bytes + (bytes === 1 ? " byte" : " bytes") + " · Editing locally";
  const verified = last && last.text === text;
  byId("state").textContent = verified
    ? "Verified · " + (last.source === browser ? "Browser" : "Tab only") + " · r" + last.revision
    : "In memory";
  byId("state").classList.toggle("verified", Boolean(verified));
  return bytes;
}

function render() {
  const bytes = updateDraft();
  if (!operator || busy) return;
  status = JSON.parse(operator.preview(bytes));
  const {plan, stores, pending} = status;
  for (const section of resources) {
    const name = section.querySelector("h3").textContent;
    const offer = stores[name];
    const toggle = section.querySelector(".toggle");
    toggle.textContent = offer ? "Detach" : "+ Attach";
    toggle.setAttribute("aria-label", (offer ? "Detach " : "Attach ") + name.toLowerCase());
    toggle.disabled = false;
    section.querySelector(".details").hidden = !offer;
    if (offer) {
      const count = offer.head === 1 ? "1 revision" : offer.head + " revisions";
      section.querySelector(".details span").textContent =
        offer.error || (offer.remaining === 0 ? offer.evidence : count);
      section.querySelector(".load").disabled = !offer.head;
    }
  }
  byId("route").textContent = pending ? "Save unverified" : plan.target || "Memory only";
  byId("reason").textContent = plan.target
    ? "Read and write checked. Space depends on the browser’s quota."
    : plan.reason;
  byId("refresh").disabled = save.disabled = false;
  save.textContent = pending ? "Check save" : plan.target ? "Save revision" :
    !stores[browser] ? "Attach browser storage" : "Check storage";
  if (plan.target) {
    const shortcut = document.createElement("kbd");
    shortcut.textContent = "Ctrl+S";
    save.append(shortcut);
  }
}

async function run(action, name = "") {
  if (busy || !operator) return;
  const frozen = action === "save" ? draft.value : "";
  busy = true;
  for (const control of document.querySelectorAll("button")) control.disabled = true;
  try {
    // Each tab has its own operator. Keep the browser origin's writers in order.
    const result = await navigator.locks.request("positron.note.v1", () =>
      JSON.parse(operator.dispatch(action, name, frozen)));
    if (result.error) {
      const full = result.error.includes("QuotaExceededError");
      feedback(full ? "Storage full. Check the save before trying again." : result.error, true);
      return;
    }
    const item = result.snapshot;
    if (item) {
      if (action === "open") {
        if (draft.value !== (last?.text ?? "") &&
            !confirm("Replace your current draft with the saved text?")) {
          feedback("Kept your current draft.");
          return;
        }
        draft.value = item.text;
      }
      last = item;
      const message = item.text === draft.value ? "Verified" : "Verified an earlier draft on";
      feedback(message + " " + item.source.toLowerCase() + " · revision " + item.revision);
    } else if (action === "attach") {
      feedback(name + " attached. Your draft is unchanged.");
    } else if (action === "detach") {
      feedback(name + " detached. Your draft is still here.");
    } else if (action === "check") {
      feedback("No matching revision found. Draft retained.");
    } else {
      feedback("Resources checked.");
    }
  } catch (error) {
    feedback(String(error), true);
  } finally {
    busy = false;
    render();
  }
}

function publish() {
  if (!status || busy) return;
  if (status.pending) return run("check");
  if (status.plan.target) return run("save", status.plan.target);
  if (!status.stores[browser]) return run("attach", browser);
  return run("refresh");
}

draft.addEventListener("input", render);
byId("refresh").onclick = () => run("refresh");
save.onclick = publish;
for (const section of resources) {
  const name = section.querySelector("h3").textContent;
  section.querySelector(".toggle").onclick = () =>
    run(status.stores[name] ? "detach" : "attach", name);
  section.querySelector(".load").onclick = () => run("open", name);
}
window.addEventListener("keydown", event => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
    event.preventDefault();
    publish();
  }
});
window.addEventListener("beforeunload", event => {
  if (busy || status?.pending || draft.value !== (last?.text ?? "")) {
    event.preventDefault();
    event.returnValue = true;
  }
});

async function start() {
  if (!navigator.locks) throw new Error("Storage requires Web Locks on a local or secure origin.");
  const source = async name => {
    const response = await fetch(name);
    if (!response.ok) throw new Error("Could not load " + name);
    return response.text();
  };
  const [runtime, core, bindings] = await Promise.all([
    loadPyodide({indexURL: new URL("./", location.href).href}),
    source("workspace.py"), source("storage.py"),
  ]);
  runtime.FS.mkdir("harness");
  runtime.FS.writeFile("harness/workspace.py", core);
  runtime.runPython(bindings);
  operator = runtime.globals.get("BrowserWorkspace")(window);
  byId("runtime").textContent = "Browser tab · Python in WebAssembly";
  render();
  feedback("Ready to write");
}

start().catch(error => {
  byId("runtime").textContent = "Operator unavailable · Draft in memory";
  feedback(String(error), true);
});
