//! Challenge a one-step notification rule without increasing handler state.
#![cfg_attr(target_os = "none", no_std, no_main)]

#[path = "../effects/handler.rs"]
mod handler;
mod plan;
#[cfg(target_os = "none")]
#[path = "../effects/port.rs"]
mod port;
use plan::Planner;

#[cfg(target_os = "none")]
extern "C" fn entry() -> ! {
    let planner = Planner::build();
    loop {
        let mode = unsafe { port::_ready() };
        assert!(mode < 32);
        let result = planner.learn((mode & 15) as usize, mode & 16 != 0, |q, live| unsafe {
            port::_observe(q.into(), live.known.into(), live.value.into())
        });
        if let Some(s) = result {
            unsafe {
                port::_selected(
                    s.code.as_ptr(),
                    s.belief.known.into(),
                    s.belief.value.into(),
                    s.table.into(),
                    s.services.into(),
                    u64::from(s.original) | (u64::from(s.counterexample) << 12),
                )
            }
        } else {
            unsafe { port::_selected(core::ptr::null(), 0, 0, 0, 0, 0) }
        }
    }
}

#[cfg(not(target_os = "none"))]
fn main() {
    use plan::history;
    let option = std::env::args().nth(1);
    let paths = option.as_deref() == Some("--paths");
    let example = option.filter(|_| !paths).map(|arg| {
        let model = arg
            .parse::<u16>()
            .expect("expected an arrival map in 0..512");
        assert!(model < 512);
        model
    });
    let planner = Planner::build();
    if paths {
        println!(
            "revise,budget,model,known,value,original,counterexample,table,services,questions"
        );
    } else if example.is_none() {
        println!("revise,budget,services,observations,reads,first");
    }
    for revise in [false, true] {
        let scores = if revise {
            planner.revisions
        } else {
            planner.roots
        };
        for (budget, score) in scores.into_iter().enumerate() {
            if revise && budget < 3 {
                continue;
            }
            let flag = u8::from(revise);
            if !paths && example.is_none() {
                println!(
                    "{flag},{budget},{},{},{},{}",
                    score.services, score.observations, score.reads, score.question
                );
                continue;
            }
            if example.is_some() && !matches!((revise, budget), (true, 9) | (false, 4)) {
                continue;
            }
            for model in 0u16..512 {
                if example.is_some_and(|n| n != model) {
                    continue;
                }
                let mut questions = Vec::new();
                let s = planner
                    .learn(budget, revise, |q, _| {
                        questions.push(q.to_string());
                        (model >> history(q) & 1).into()
                    })
                    .unwrap();
                assert_eq!(handler::rehearse(&s.code), Some(s.table));
                let qs = questions.join(" ");
                if paths {
                    println!(
                        "{flag},{budget},{model},{},{},{},{},{},{},{qs}",
                        s.belief.known,
                        s.belief.value,
                        s.original,
                        s.counterexample,
                        s.table,
                        s.services
                    );
                } else {
                    let name = if revise { "Revise" } else { "Plan" };
                    println!("{name} with up to {budget} observations, questions {qs}");
                    if revise {
                        println!("  Original {:#05x}", s.original);
                        if s.counterexample != 0 {
                            println!(
                                "  Would skip a ready packet on question {}",
                                s.counterexample
                            );
                        }
                    }
                    println!(
                        "  Final {:#05x}, {} arrival maps possible",
                        s.table,
                        512 >> s.belief.known.count_ones()
                    );
                }
            }
        }
    }
}

#[cfg(test)]
mod tests;
