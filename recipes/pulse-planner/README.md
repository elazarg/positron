# pulse-planner — IRQ-driven actuator proposals

A finite burst of RTC alarms generates one proposal per interrupt. The planner's
code, stack, configuration and proposal mailbox fit in one 64 KiB cell. Its two
additional PMP grants cover the RTC page and the hart's PLIC claim page. The
actuator journal belongs to a separate commit hart.

For each burst the operator supplies the epoch, starting ticket and sequence,
sample count, period and expiry interval. The last alarm is completed without
rearming. The operator waits for the last commit, withdraws the route, and
installs the next burst after the world transition.
