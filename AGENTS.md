# Working in POSITRON

The owner's standing instruction is to document, commit and push each completed
change unless they give different instructions for that task.

- Update the relevant guides and examples with the work. Explain how to
  reproduce the result, what the evidence shows and what remains unverified.
  Keep the status in `README.md` and `PLAN.md` accurate. Update `DESIGN.md`
  when the design changes.
- Run the checks relevant to the change. Review the staged diff and include
  supporting measurements under `bench/results/` when publishing an experiment.
  Keep private sessions, credentials, scratch runs and build outputs out of Git.
- On the enrolled ThinkPad, stage each completed portable release for the
  dedicated SanDisk using [the refresh guide](bench/dev_cycle/README.md#refresh-the-enrolled-sandisk).
  Check the readback when attached. If absent, leave the tested release
  queued for its next mount. Never substitute a different USB drive.
- Commit the task's changes and push to the current branch's upstream. Preserve
  unrelated work. Verify the remote commit and report the commit ID, tests and
  any remaining limitations. If publishing is blocked, describe the blocker.
