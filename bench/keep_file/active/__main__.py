"""Cut the simulated USB during editing and reopen it in a fresh VM."""

from bench.keep_file.local import runner

from . import build, trial

if __name__ == "__main__":
    runner.main(__doc__, build.bundle, trial.scenario)
