"""Run the keyboard notebook from cold USB bytes without a controller."""

from . import build, controls, runner, trial


def scenario(app, raw):
    rows, final = trial.chain(app, raw)
    print(app.accel, "cut", flush=True)
    return rows, final, [controls.cut(app, raw)]


if __name__ == "__main__":
    runner.main(__doc__, build.bundle, scenario)
