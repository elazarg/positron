//! Host-only exhaustive check for at most two changes of wake latency.
//! Run from the repository root so Cargo picks the host toolchain.
use reflex_lab::learn::{learn, Delays, Strategy, GAPS, LIMIT};
use reflex_lab::pad::{repair, Model};
use std::{hint::black_box, time::Instant};

fn profiles() -> Vec<Delays> {
    let mut all = Vec::new();
    for warm in 0..LIMIT {
        all.push([warm; GAPS]);
        for i in 1..GAPS {
            for next in (0..LIMIT).filter(|n| *n != warm) {
                let mut d = [warm; GAPS];
                d[i..].fill(next);
                all.push(d);
                for j in i + 1..GAPS {
                    for last in (0..LIMIT).filter(|n| *n != next) {
                        let mut changed = d;
                        changed[j..].fill(last);
                        all.push(changed);
                    }
                }
            }
        }
    }
    assert_eq!(all.len(), 42008);
    all
}

fn count(d: Delays, strategy: Strategy) -> u64 {
    let result = learn(strategy, |g, t| d[g as usize] <= t);
    assert_eq!(result.delays, Some(d));
    assert_eq!(result.revision != 0, !d.is_sorted());
    result.probes.into()
}

// Independently count the searches used by the Python controller. From
// the preceding answer walk down to the last pending tick, or up to ready.
fn controls(d: Delays) -> [u64; 3] {
    let linear = d.iter().map(|v| u64::from(*v) + 1).sum();
    let binary = d.iter().map(|v| if *v < 2 { 4 } else { 3 }).sum();
    let mut previous = u64::from(d[0]) + 1;
    for p in d.windows(2) {
        previous += 1 + u64::from(p[0].abs_diff(p[1]));
        if p[1] <= p[0] && p[1] > 0 {
            previous += 1;
        }
    }
    [linear, binary, previous]
}

fn compare(all: &[Delays]) {
    let mut totals = [[0u64; 9]; 4];
    for &d in all {
        let predict = count(d, Strategy::Predict);
        let split = count(d, Strategy::Split);
        let [linear, binary, previous] = controls(d);
        let group = if d.iter().all(|v| *v == d[0]) {
            0
        } else if d.is_sorted() {
            1
        } else {
            2
        };
        for index in [group, 3] {
            let row = &mut totals[index];
            for (cell, n) in row
                .iter_mut()
                .zip([1, linear, binary, previous, split, predict])
            {
                *cell += n;
            }
            row[if predict < previous {
                6
            } else if predict == previous {
                7
            } else {
                8
            }] += 1;
        }
    }
    println!("shape,profiles,linear,binary,previous,split,predict,wins_vs_previous,ties,losses");
    for (name, row) in ["flat", "rising", "has_drop", "all"].iter().zip(totals) {
        print!("{name}");
        for n in row {
            print!(",{n}");
        }
        println!();
    }
}

fn timing(all: &[Delays]) {
    println!("pass,profiles,repairs,edges,forks,instructions,elapsed_ns");
    for pass in 0..=7 {
        let (mut changes, mut edges, mut forks, mut steps) = (0, 0, 0, 0);
        let start = Instant::now();
        for &d in all {
            let model = Model::from_sample(d, [1, 32, 32, 0, 3]).unwrap();
            let result = black_box(repair(black_box(&model)).unwrap());
            assert_eq!(result.candidate.delays, d);
            changes += result.repairs;
            edges += result.counts.edges;
            forks += result.counts.forks;
            steps += result.counts.instructions;
        }
        let elapsed = start.elapsed().as_nanos();
        println!(
            "{pass},{},{changes},{edges},{forks},{steps},{elapsed}",
            all.len()
        );
    }
}

fn main() {
    let all = profiles();
    match std::env::args().nth(1).as_deref() {
        None => compare(&all),
        Some("--timing") => timing(&all),
        _ => panic!("expected no arguments or --timing"),
    }
}
