"use strict";

const byId = id => document.getElementById(id);
const draft = byId("draft");
const save = byId("save");
const resources = [byId("browser"), byId("session")];
const browser = "Browser storage";
let operator, status, last, busy = "";
let timer, delay = 1000;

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
  const {plan, stores, pending, report, queued} = status;
  document.querySelector(".px-monitor").dataset.tone = report.tone;
  byId("state").textContent = report.now;
  byId("ram").textContent = report.evidence;
  document.querySelector(".px-next .px-label").textContent = report.target ? "Next save" : "Next";
  byId("route").textContent = report.next;
  byId("reason").textContent = report.detail;
  if (busy) return;
  if (queued) {
    document.querySelector(".px-next .px-label").textContent = "Next";
    byId("route").textContent = "Recheck " + queued.toLowerCase();
    byId("reason").textContent = status.reason + ". Later edits need a separate save.";
  }
  for (const section of resources) {
    const name = section.querySelector("h3").textContent;
    const offer = stores[name];
    const toggle = section.querySelector(".toggle");
    toggle.textContent = offer ? "Detach" : "+ Attach";
    toggle.setAttribute("aria-label", (offer ? "Detach " : "Attach ") + name.toLowerCase());
    toggle.disabled = name === queued;
    section.querySelector(".details").hidden = !offer;
    if (offer) {
      const count = offer.head === 1 ? "1 revision" : offer.head + " revisions";
      section.querySelector(".details span").textContent =
        offer.error || (offer.remaining === 0 ? offer.evidence : count);
      section.querySelector(".load").disabled = Boolean(queued) || !offer.head;
      const keep = section.querySelector(".keep");
      keep.disabled = queued ? name !== queued : pending;
      keep.textContent = name === queued ? (pending ? "Stop checks" : "Cancel copy") : "Keep when ready";
      keep.setAttribute("aria-label", keep.textContent + " · " + name);
    }
  }
  byId("refresh").disabled = byId("stats").disabled = save.disabled = false;
  save.textContent = queued ? "Check queued copy" : pending ? "Check save" : plan.target ? "Save revision" :
    !stores[browser] ? "Attach browser storage" : "Check storage";
  if (!queued && plan.target) {
    const shortcut = document.createElement("kbd");
    shortcut.textContent = "Ctrl+S";
    save.append(shortcut);
  }
}

async function run(action, name = "") {
  if (busy || !operator) return;
  clearTimeout(timer);
  const frozen = action === "save" || action === "keep" ? draft.value : "";
  if (action === "keep") delay = 1000;
  busy = {
    keep: "Queuing copy…", resume: "Checking queued copy…", cancel: "Stopping checks…",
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
    } else if (result.message) {
      feedback(result.message);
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
    if (status.queued) {
      timer = setTimeout(() => run("resume"), delay);
      delay = Math.min(15000, delay * 2);
    }
  }
}

function publish() {
  if (!status || busy) return;
  if (status.queued) return run("resume");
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
byId("refresh").onclick = () => run(status.queued ? "resume" : "refresh");
save.onclick = publish;
for (const section of resources) {
  const name = section.querySelector("h3").textContent;
  section.querySelector(".toggle").onclick = () =>
    run(status.stores[name] ? "detach" : "attach", name);
  section.querySelector(".load").onclick = () => run("open", name);
  section.querySelector(".keep").onclick = () =>
    run(status.queued === name ? "cancel" : "keep", name);
}
window.addEventListener("keydown", event => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
    event.preventDefault();
    publish();
  }
});
window.addEventListener("beforeunload", event => {
  if (busy || status?.pending || status?.queued || draft.value !== (last?.text ?? "")) {
    event.preventDefault();
    event.returnValue = true;
  }
});

async function start() {
  if (!navigator.locks) throw new Error("Storage requires Web Locks on a local or secure origin.");
  const runtime = await loadWorkspace();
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
