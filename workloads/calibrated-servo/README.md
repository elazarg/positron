# calibrated-servo — replaceable native servo policy

An independently linked RV64 ELF implementing the servo proposal mailbox ABI.
It proposes half the position error and advertises a calibrated gain of two
with zero offset. Run `install build/workloads/calibrated-servo.elf` inside
`./positron world servo`. The output owner checks its proposals against the
observed plant before granting a tick. `restart learner` reinstalls the online
estimator.
