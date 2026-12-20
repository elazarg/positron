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

function saveLabel({counting, queued, pending, plan, stores}) {
  if (counting) return "Check report";
  if (queued) return "Check queued copy";
  if (pending) return "Check save";
  if (plan.target) return "Save revision";
  return stores[browser] ? "Check storage" : "Attach browser storage";
}

function render() {
  const bytes = updateDraft();
  if (!operator) return;
  const verified = last && last.text === draft.value
    ? (last.source === browser ? "Browser" : "Tab only") + " · r" + last.revision : "";
  status = JSON.parse(operator.preview(bytes, verified, busy));
  const {plan, stores, pending, report, queued, counting} = status;
  document.querySelector(".px-monitor").dataset.tone = report.tone;
  byId("state").textContent = report.now;
  byId("ram").textContent = report.evidence;
  document.querySelector(".px-next .px-label").textContent = report.target ? "Next save" : "Next";
  byId("route").textContent = report.next;
  byId("reason").textContent = report.detail;
  if (busy) return;
  if (queued) {
    document.querySelector(".px-next .px-label").textContent = "Next";
    byId("route").textContent = (counting ? "Keep counts in " : "Recheck ") + queued.toLowerCase();
    byId("reason").textContent = status.reason +
      (counting ? ". The draft needs its own save." : ". Later edits need a separate save.");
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
      section.querySelector(".load").disabled = Boolean(queued) || pending || !offer.head;
      const earlier = section.querySelector(".earlier");
      earlier.hidden = !(offer.head > 1);
      earlier.disabled = Boolean(queued) || pending;
      earlier.setAttribute("aria-label", "Open earlier revision · " + name);
      for (const reportOnly of [false, true]) {
        const button = section.querySelector(reportOnly ? ".counts" : ".keep");
        const active = name === queued && counting === reportOnly;
        button.disabled = !active && (Boolean(queued) || pending);
        const label = reportOnly ? "Keep counts" : "Keep when ready";
        const cancel = reportOnly ? "Cancel report" : "Cancel copy";
        button.textContent = active ? (pending ? "Stop checks" : cancel) : label;
        button.setAttribute("aria-label", button.textContent + " · " + name);
      }
    }
  }
  byId("refresh").disabled = byId("stats").disabled = save.disabled = false;
  save.textContent = saveLabel(status);
  if (!queued && plan.target) {
    const shortcut = document.createElement("kbd");
    shortcut.textContent = "Ctrl+S";
    save.append(shortcut);
  }
}

async function run(action, name = "", revision) {
  if (busy || !operator) return;
  clearTimeout(timer);
  const keep = action === "keep" || action === "keep-counts";
  const frozen = action === "save" || keep ? draft.value : "";
  if (keep) delay = 1000;
  busy = {
    "keep-counts": "Preparing counts…",
    keep: "Queuing copy…", resume: "Checking queued copy…", cancel: "Stopping checks…",
    save: "Saving revision…", check: "Checking save…", open: "Reading revision…",
    refresh: "Checking storage…", attach: "Attaching storage…", detach: "Detaching storage…",
  }[action];
  render();
  for (const control of document.querySelectorAll("button")) control.disabled = true;
  try {
    // Each tab has its own operator. Keep the browser origin's writers in order.
    const result = await navigator.locks.request("positron.note.v1", () =>
      JSON.parse(revision === undefined ? operator.dispatch(action, name, frozen)
        : operator.dispatch(action, name, frozen, revision)));
    if (result.error) {
      const full = result.error.includes("QuotaExceededError");
      feedback(full ? "Storage full. Check the save before trying again." : result.error, true);
      return;
    }
    const item = result.snapshot;
    if (item?.counts) {
      feedback("Counts verified in " + item.source.toLowerCase() + " · revision " + item.revision);
    } else if (item) {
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
  section.querySelector(".earlier").onclick = () => {
    const max = status.stores[name].head - 1;
    const value = prompt(name + " · Choose a revision from 1 to " + max, String(max));
    if (value === null) return;
    if (!/^[1-9][0-9]*$/.test(value) || Number(value) > max) {
      feedback("Choose a revision from 1 to " + max + ".", true);
      return;
    }
    run("open", name, Number(value));
  };
  section.querySelector(".keep").onclick = () =>
    run(status.queued === name ? "cancel" : "keep", name);
  section.querySelector(".counts").onclick = () =>
    run(status.queued === name ? "cancel" : "keep-counts", name);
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
