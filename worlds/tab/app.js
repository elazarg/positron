"use strict";

const byId = id => document.getElementById(id);
const draft = byId("draft");
const save = byId("save");
const resources = [byId("browser"), byId("session")];
const browser = "Browser storage";
let operator, status, last, busy = "";

function feedback(message, error = false) {
  byId("feedback").textContent = message;
  byId("feedback").classList.toggle("error", error);
}

function updateDraft() {
  const text = draft.value;
  const words = text.match(/\S+/gu)?.length ?? 0;
  byId("count").textContent = words + (words === 1 ? " word" : " words");
  const bytes = new TextEncoder().encode(text).length;
  return bytes;
}

function render() {
  const bytes = updateDraft();
  if (!operator) return;
  const verified = last && last.text === draft.value
    ? (last.source === browser ? "Browser" : "Tab only") + " · r" + last.revision : "";
  status = JSON.parse(operator.preview(bytes, verified, busy));
  const {plan, stores, pending, report} = status;
  document.querySelector(".px-monitor").dataset.tone = report.tone;
  byId("state").textContent = report.now;
  byId("ram").textContent = report.evidence;
  document.querySelector(".px-next .px-label").textContent = report.target ? "Next save" : "Next";
  byId("route").textContent = report.next;
  byId("reason").textContent = report.detail;
  if (busy) return;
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
  byId("refresh").disabled = byId("stats").disabled = save.disabled = false;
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
  busy = {
    save: "Saving revision…", check: "Checking save…", open: "Reading revision…",
    refresh: "Checking storage…", attach: "Attaching storage…", detach: "Detaching storage…",
  }[action];
  render();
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
        byId("result").textContent = "";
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
    busy = "";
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

draft.addEventListener("input", () => {
  byId("result").textContent = "";
  render();
});
byId("stats").onclick = () => {
  const {source, characters, lines} = JSON.parse(operator.count(draft.value));
  const amount = (n, unit) => n + " " + unit + (n === 1 ? "" : "s");
  byId("result").textContent = [
    source === "local" ? "Local" : source, amount(characters, "character"), amount(lines, "line"),
  ].join(" · ");
};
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
  const [runtime, core, view, bindings] = await Promise.all([
    loadPyodide({indexURL: new URL("./", location.href).href}),
    source("workspace.py"), source("report.py"), source("storage.py"),
  ]);
  runtime.FS.mkdir("harness");
  runtime.FS.writeFile("harness/workspace.py", core);
  runtime.FS.mkdir("harness/monitor");
  runtime.FS.writeFile("harness/monitor/workspace.py", view);
  runtime.runPython(bindings);
  operator = runtime.globals.get("BrowserWorkspace")(window);
  byId("runtime").textContent = "Browser tab · Python in WebAssembly";
  render();
  feedback("Ready to write");
}

start().catch(error => {
  byId("runtime").textContent = "Operator unavailable · Draft in memory";
  byId("route").textContent = "Reload to retry";
  byId("reason").textContent = "Copy your draft before reloading.";
  feedback(String(error), true);
});
