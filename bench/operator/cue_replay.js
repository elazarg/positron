"use strict";
const el = id => document.getElementById(id);
const data = JSON.parse(el("data").textContent);
const canvas = el("grid");
const ctx = canvas.getContext("2d");
const options = key => [...document.querySelectorAll("[data-" + key + "]")];
const label = b => b ? "Held" : "Clear";
const effect = (a, b) => b === null ? "No prediction" : a === b ? "No change" : b ? "Hold the chart" : "Resume the chart";
let step = 0, mode = "current", revision = 0;

function swatch(cell, color) {
  const dot = document.createElement("i");
  dot.className = "swatch";
  dot.style.backgroundColor = "#" + color;
  cell.replaceChildren(dot, "#" + color.toUpperCase());
}

function line(id, title, detail) {
  const small = document.createElement("span");
  small.textContent = detail;
  el(id).replaceChildren(title, small);
}

function showTotals(name) {
  const [ok, wrong, unknown] = data.totals[name];
  const n = ok + wrong + unknown;
  const claim = wrong ? wrong + " wrong" : unknown ? unknown + " withheld" : ok + " correct";
  el("count").textContent = claim + " out of " + n;
  el("counts").textContent = ok + " correct · " + wrong + " wrong · " + unknown + " withheld";
  [...el("scale").children].forEach((bar, i) => bar.style.width = (100 * [ok, wrong, unknown][i] / n) + "%");
}

async function draw(source, masked) {
  const current = ++revision;
  canvas.setAttribute("aria-label", "Sampled " + source.view + " view of " + source.source);
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  try {
    const compressed = Uint8Array.from(atob(source.grid), c => c.charCodeAt(0));
    const stream = new Blob([compressed]).stream().pipeThrough(new DecompressionStream("deflate"));
    const rgb = new Uint8Array(await new Response(stream).arrayBuffer());
    if (current !== revision) return;
    if (rgb.length !== data.width * data.height * 3) throw Error();
    const image = ctx.createImageData(data.width, data.height);
    for (let i = 0, p = 0; i < rgb.length; i += 3, p += 4) {
      image.data[p] = rgb[i];
      image.data[p + 1] = rgb[i + 1];
      image.data[p + 2] = rgb[i + 2];
      image.data[p + 3] = 255;
    }
    ctx.putImageData(image, 0, 0);
    if (masked) ctx.clearRect(data.x, data.y, 1, 1);
  } catch {
    if (current === revision) el("origin").textContent = "Grid unavailable in this browser";
  }
}

function render() {
  const boot = data.boots[el("boot").selectedIndex];
  const row = boot.cases[el("card").selectedIndex][step];
  if (!row.old && mode === "previous") mode = "current";
  for (const button of options("step")) button.setAttribute("aria-pressed", +button.dataset.step === step);
  for (const button of options("mode")) {
    button.disabled = button.dataset.mode === "previous" && !row.old;
    button.setAttribute("aria-pressed", button.dataset.mode === mode);
  }
  const previous = mode === "previous", masked = mode === "masked";
  const picture = previous ? row.old : row.picture;
  const target = row.picture.source;
  if (!previous) el("confirm").checked = false;
  const checked = previous && el("confirm").checked;
  const forecast = checked ? null : row[mode];
  const correct = forecast === row.after;
  el("origin").textContent = picture.view + " · " + picture.source;
  el("picture").classList.toggle("masked", masked);
  if (masked) el("sample").textContent = "Cue withheld";
  else swatch(el("sample"), picture.sample);
  draw(picture, masked);

  el("guard").hidden = !previous;
  el("scope").textContent = row.old
    ? "The previous picture was taken after the second press on " + row.old.source + "."
    : step ? "Choose First to try a picture from the previous card."
    : "This was the first card in the recording. There is no earlier picture.";
  const change = "Bit " + row.before + " → " + row.after;
  line("initial", target + " selected", "Held bit " + row.before + " · next request " + row.next);
  line("forecast", effect(row.before, forecast), checked ? "Selection mismatch" : masked
    ? "Missing color sample" : "Expected bit " + row.before + " → " + forecast);
  line("actual", effect(row.before, row.after), change + " · next request " + (row.next + 1));
  el("verdict").dataset.tone = forecast === null ? "attention" : correct ? "confirmed" : "fault";
  el("judgment").textContent = forecast === null ? "Withheld" : correct ? "Matched" : "Mismatch";
  el("result").textContent = checked ? "Wait for a new picture" : masked ? "The learned cue is missing"
    : previous ? correct ? "Right by coincidence" : "The picture was stale"
    : effect(row.before, row.after);
  el("reason").textContent = checked
    ? "The picture shows " + picture.source + ". The selected card is " + target + ". This check cannot detect an older picture of the same card."
    : masked ? "Without that sample the learner withholds its answer, even if the held bit is available."
    : previous ? "The bit agrees, but the picture belongs to " + picture.source + ". Try checking the selection."
    : "Ganglion used the circled color and the held bit to predict the effect. The next report confirmed it.";
  showTotals(checked ? "selection_checked" : previous ? "stale" : masked ? "masked" : "grid");
}

canvas.width = data.width;
canvas.height = data.height;
el("locator").style.left = 100 * (data.x + .5) / data.width + "%";
el("locator").style.top = 100 * (data.y + .5) / data.height + "%";
el("position").textContent = "The circle marks logical pixel (" + data.x * 4 + ", " + data.y * 4 +
  ") on the letter P. A different layout could invalidate this cue. The picture shows one sample every eight physical pixels.";
for (const [i, boot] of data.boots.entries()) el("boot").add(new Option(boot.name + " · " + boot.accel, i));
for (const [i, pair] of data.boots[0].cases.entries()) {
  const source = pair[0].picture;
  el("card").add(new Option(source.view + " · " + source.source, i));
}
for (const example of data.examples) {
  const row = el("examples").insertRow();
  example.forEach((value, i) => {
    const cell = row.insertCell();
    if (i === 1) swatch(cell, value);
    else cell.textContent = i === 0 ? value : value + " · " + label(value);
  });
}
el("card").selectedIndex = 2;
el("card").onchange = el("boot").onchange = el("confirm").onchange = render;
for (const button of options("step")) button.onclick = () => { step = +button.dataset.step; render(); };
for (const button of options("mode")) button.onclick = () => { mode = button.dataset.mode; render(); };
render();
