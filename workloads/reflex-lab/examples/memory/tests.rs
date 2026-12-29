use super::handler;
use super::plan::{history, Belief, Planner};

#[test]
fn service_drains_the_hidden_slot() {
    assert_eq!(history(4), 0); // skip twice
    assert_eq!(history(37), 2); // the first report is still there
    assert_eq!(history(69), 6); // read data, skip
    assert_eq!(history(101), 7); // read data, then empty
    assert_eq!(history(103), 8); // data twice
}

#[test]
fn a_later_input_can_disprove_the_earlier_rule() {
    let planner = Planner::build();
    for (model, original, final_table) in [
        (511, 0xaaa, 0xaaa),
        (219, 0x69a, 0x69a),
        (27, 0x69a, 0x7df),
        (255, 0xaaa, 0xeba),
    ] {
        let result = planner
            .learn(9, true, |q, _| (model >> history(q)) & 1)
            .unwrap();
        assert_eq!(result.original, original);
        let expected = match model {
            27 => 69,
            255 => 103,
            _ => 0,
        };
        assert_eq!(result.counterexample, expected);
        assert_eq!(result.table, final_table);
        assert_eq!(result.belief.covers(original), original == final_table);
    }
}

#[test]
fn unknown_or_conflicting_signals_require_both_decisions() {
    let unknown = Belief::default();
    assert!(unknown.covers(0xfff));
    for i in 0..12 {
        assert!(!unknown.covers(0xfff ^ (1 << i)));
    }
    let known = Belief {
        known: 0x49,
        value: 0x49,
    };
    assert!(known.covers(0xfbe));
    assert!(!Belief {
        value: 0x48,
        ..known
    }
    .covers(0xfbe));
    assert!(!Belief {
        known: 0x09,
        value: 0x09
    }
    .covers(0xfbe));
}

#[test]
fn missing_evidence_never_releases_the_optimistic_proposal() {
    let planner = Planner::build();
    for bad in [255, 2, u64::MAX] {
        for position in 0..9 {
            let mut n = 0;
            assert!(planner
                .learn(9, true, |_, _| {
                    n += 1;
                    if n == position + 1 {
                        bad
                    } else {
                        1
                    }
                })
                .is_none());
            assert_eq!(n, position + 1);
        }
    }
    assert!(planner.learn(2, true, |_, _| unreachable!()).is_none());
    assert!(planner.learn(10, false, |_, _| unreachable!()).is_none());
}

#[test]
fn every_leaf_and_root_cost_agree() {
    let planner = Planner::build();
    for revise in [false, true] {
        for budget in (if revise { 3 } else { 0 })..=9 {
            let mut counts = (0, 0, 0);
            for model in 0u16..512 {
                let s = planner
                    .learn(budget, revise, |q, b| {
                        assert_eq!(model & b.known, b.value);
                        counts.1 += 1;
                        counts.2 += (q >> 5).count_ones() as u16;
                        (model >> history(q) & 1).into()
                    })
                    .unwrap();
                assert_eq!(model & s.belief.known, s.belief.value);
                assert_eq!(handler::rehearse(&s.code), Some(s.table));
                assert!(s.belief.covers(s.table));
                counts.0 += s.services / (512 >> s.belief.known.count_ones());
            }
            let root = if revise {
                planner.revisions[budget]
            } else {
                planner.roots[budget]
            };
            assert_eq!(counts, (root.services, root.observations, root.reads));
        }
    }
}
