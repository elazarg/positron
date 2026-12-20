"""Export an offline, read-only replay of the four measured desktop boots."""

import argparse
import base64
import json
import zlib
from pathlib import Path

from bench.operator import visual_cue as trial
from bench.operator.body_check import require
from harness.monitor import web_assets

UI = Path(__file__).with_name("cue_replay")
VIEWS = {"map": "Map", "performance": "Stats"}
CARDS = (
    "",
    "Bluetooth",
    "Processor",
    "Wired mouse",
    "Keyboard",
    "Display",
    "Wi-Fi",
    "I2C host",
    "Touchpad",
)


def screen(sample, cue):
    raw = trial.picture(sample)
    start = cue.index * 3
    return {
        "source": CARDS[sample["pin"]],
        "view": VIEWS[sample["view"]],
        "sample": raw[start : start + 3].hex(),
        "grid": base64.b64encode(zlib.compress(raw, 9)).decode("ascii"),
    }


def replay(report):
    # Validate the whole experiment before extracting any interactive case.
    scores = trial.score(report)
    models = {}
    for train in report["training"]:
        model, _ = trial.learn(train["cases"])
        require(len(model.cues) == 1, "This display expects a single learned cue")
        models[train["accel"]] = model
    require(models["kvm"] == models["tcg"], "Different calibrations")
    model = models["kvm"]
    cue = model.cues[0]
    y, x = divmod(cue.index, trial.WIDTH)
    names = {p.name.upper(): p.name for p in trial.desktop.PROFILES}
    boots = []
    for guest in report["tests"]:
        cases = []
        prior = None
        for case in guest["cases"]:
            samples = case["samples"]
            actions = []
            for step, recorded in enumerate(case["forecasts"]):
                before, after = samples[step : step + 2]
                action = {
                    "before": before["held"],
                    "after": after["held"],
                    "next": before["sequence"],
                    "current": recorded["grid"],
                    "picture": screen(before, cue),
                    "masked": model.predict(
                        trial.picture(before), before["held"], missing={cue.index}
                    ),
                }
                if prior is not None and step == 0:
                    require(
                        prior["pin"] != before["pin"], "Old selection did not change"
                    )
                    action["previous"] = model.predict(
                        trial.picture(prior), before["held"]
                    )
                    action["old"] = screen(prior, cue)
                actions.append(action)
            cases.append(actions)
            prior = samples[-1]
        boots.append(
            {
                "name": names[guest["title"]],
                "accel": guest["accel"].upper(),
                "cases": cases,
            }
        )
    examples = []
    for case in report["training"][0]["cases"]:
        for before, after in zip(case["samples"][:2], case["samples"][1:], strict=True):
            examples.append(
                [
                    CARDS[before["pin"]],
                    screen(before, cue)["sample"],
                    before["held"],
                    after["held"],
                ]
            )
    totals = {}
    for accel in scores.values():
        for device, rows in accel.items():
            if device == "cues":
                continue
            for name in ("grid", "stale", "selection_checked", "masked"):
                row = rows[name]
                result = totals.setdefault(name, [0, 0, 0])
                for i, key in enumerate(("correct", "wrong", "unknown")):
                    result[i] += row[key]
    return {
        "x": x,
        "y": y,
        "width": trial.WIDTH,
        "height": trial.HEIGHT,
        "boots": boots,
        "examples": examples,
        "totals": totals,
    }


def html():
    assets = web_assets()
    icon = base64.b64encode(assets["positron.svg"][1]).decode("ascii")
    css = (
        assets["monitor.css"][1]
        .decode()
        .replace("positron.svg", f"data:image/svg+xml;base64,{icon}")
    )
    payload = json.dumps(replay(trial.load(trial.ARCHIVE)), separators=(",", ":"))
    values = {
        "style": css + "\n" + UI.with_suffix(".css").read_text(encoding="utf-8"),
        "script": UI.with_suffix(".js").read_text(encoding="utf-8"),
        "record": payload.replace("<", r"\u003c"),
    }
    page = UI.with_suffix(".html").read_text(encoding="utf-8")
    for name, text in values.items():
        marker = "{{" + name + "}}"
        require(page.count(marker) == 1, f"Wrong number of {name} markers")
        page = page.replace(marker, text)
    return page


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path, help="New .html file to open in a browser")
    target = p.parse_args().output
    if target.suffix != ".html":
        p.error("Choose a new .html file")
    content = html()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        stream.write(content)
    print(target.resolve().as_uri())


if __name__ == "__main__":
    main()
