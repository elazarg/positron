//! Select a readback method for a confirmed workspace revision.
#![cfg_attr(target_os = "none", no_std, no_main)]

mod handler;
mod plan;
#[cfg(target_os = "none")]
#[path = "../effects/port.rs"]
mod port;

#[cfg(target_os = "none")]
extern "C" fn entry() -> ! {
    loop {
        let request = unsafe { port::_ready() };
        let (size, prior) = (request as u16, (request >> 16) as u16);
        let (live, proposal) = if request >> 32 == 1 {
            (prior, plan::attempt(size, prior))
        } else {
            let live = plan::learn(size, prior, |q, before| unsafe {
                port::_observe(q.into(), before.into(), 0)
            });
            (live, (live & 15 != 0).then(|| (1 << live.ilog2(), [0; 3])))
        };
        if let Some((unit, [reject, quiet, charged])) = proposal {
            let code = handler::emit(unit);
            assert!(handler::rehearse(&code, unit));
            unsafe {
                port::_selected(
                    code.as_ptr(),
                    live.into(),
                    unit.into(),
                    reject.into(),
                    quiet.into(),
                    charged.into(),
                )
            }
        } else {
            unsafe { port::_selected(core::ptr::null(), live.into(), 0, 0, 0, 0) }
        }
    }
}

#[cfg(not(target_os = "none"))]
fn main() {
    if std::env::args().nth(1).as_deref() == Some("--decisions") {
        // One size in each interval with identical read spans. A zero unit
        // means the planner declined the read and made no predictions.
        println!("size,prior,unit,reject,quiet,charged");
        for size in (1..=plan::MAX).step_by(plan::BLOCK.into()) {
            for prior in 1..=plan::ALL {
                let (unit, [reject, quiet, charged]) =
                    plan::attempt(size, prior).unwrap_or_default();
                println!("{size},{prior},{unit},{reject},{quiet},{charged}");
            }
        }
        return;
    }
    for size in [3, 513, 1537, 4096] {
        let live = plan::learn(size, plan::ALL, |q, before| {
            println!("{size} bytes: {before:09b} ask {q} blocks");
            2
        });
        let (unit, _) = plan::attempt(size, live).unwrap();
        assert!(handler::rehearse(&handler::emit(unit), unit));
        println!(
            "{size} bytes: {live:09b} read {} blocks",
            plan::rounded(size, unit)
        );
    }
}

#[cfg(test)]
mod tests {
    use super::{handler, plan::*};

    #[test]
    fn every_model_and_service_size() {
        for unit in [1, 2, 4, 8] {
            let code = handler::emit(unit);
            assert!(handler::rehearse(&code, unit));
            for size in 1..=MAX {
                let smallest = (1..=8)
                    .find(|b| b % unit == 0 && b * BLOCK >= size)
                    .unwrap();
                assert_eq!(rounded(size, unit), smallest);
            }
        }
        // Each 512-byte interval gives the same set of possible actions.
        for n in 1..=8 {
            let size = n * BLOCK;
            for model in 0..9 {
                let mut seen = 0;
                let live = learn(size, ALL, |q, before| {
                    assert_ne!(before & (1 << model), 0);
                    assert_eq!(seen & q, 0);
                    seen |= q;
                    if model == 8 || q < 1 << (model % 4) {
                        0
                    } else if model < 4 {
                        2
                    } else {
                        1
                    }
                });
                assert_ne!(live & (1 << model), 0);
                if model < 4 {
                    assert!(live <= 15);
                    assert_eq!(rounded(size, 1 << live.ilog2()), rounded(size, 1 << model));
                } else {
                    assert_eq!(live & 15, 0);
                }
                // Only the current attachment can lend its prior to another worker.
                assert_eq!(learn(size, live, |_, _| panic!()), live);
            }
        }
    }

    #[test]
    fn sizes_can_leave_different_uncertainty() {
        let live = learn(MAX, ALL, |q, _| {
            assert_eq!(q, 8);
            2
        });
        assert_eq!(live, 15);
        let smaller = learn(3, live, |_, _| 2);
        assert_eq!(smaller, 1);
    }

    #[test]
    fn decline_missing_impossible_and_edited() {
        for (size, prior) in [(0, ALL), (MAX + 1, ALL), (1, 512), (1, 0)] {
            assert_eq!(learn(size, prior, |_, _| panic!()), 0);
        }
        for value in [3, 4, u64::MAX] {
            assert_eq!(learn(3, ALL, |_, _| value), 0);
        }
        assert_eq!(learn(3, ALL, |_, live| if live == ALL { 2 } else { 1 }), 0);
        for i in [2, 5, 10, 13, 14] {
            let mut code = handler::emit(1);
            code[i] = 0x13; // nop
            assert!(!handler::rehearse(&code, 1));
        }
        assert!(!handler::rehearse(&handler::emit(2), 1));
    }

    #[test]
    fn smallest_safe_trial_for_every_prior() {
        for live in 0..=ALL {
            for size in (1..=MAX).step_by(512) {
                let Some((unit, groups)) = attempt(size, live) else {
                    assert_eq!(live & 15, 0);
                    continue;
                };
                let blocks = rounded(size, unit);
                let possible = |n: u16| (0..4).any(|i| live & (1 << i) != 0 && n % (1 << i) == 0);
                assert_eq!(
                    (1..=8).find(|b| b * BLOCK >= size && possible(*b)),
                    Some(blocks)
                );
                for i in 0..9 {
                    let outcome = if i == 8 || blocks % (1 << (i % 4)) != 0 {
                        0
                    } else if i < 4 {
                        2
                    } else {
                        1
                    };
                    assert_eq!(groups[outcome] & (1 << i), live & (1 << i));
                }
                assert_eq!(
                    groups.iter().map(|g| g.count_ones()).sum::<u32>(),
                    live.count_ones()
                );
                if let Some((larger, _)) = attempt(size, groups[0]) {
                    assert!(rounded(size, larger) > blocks);
                }
            }
        }
        assert!(attempt(0, ALL).is_none());
        assert!(attempt(4097, ALL).is_none());
    }
}
