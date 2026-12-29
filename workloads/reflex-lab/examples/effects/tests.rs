use super::machine::{Model, COUNT, TABLES};
use super::plan::{Belief, NO_WITNESS};
use super::{handler, Planner, Task};

const STRICT: Task = Task {
    can_wait: false,
    feedback: true,
};

#[test]
fn extra_reads_can_make_a_safe_rule_unsafe() {
    // A controller that signals each new report except after an empty read.
    let device = Model(98);
    assert_eq!(device.cost(STRICT, 0xaaa), Some(2048));
    assert_eq!(device.cost(STRICT, 0xaab), None);
    assert_eq!(device.cost(STRICT, 0xfff), Some(13 * 512));
}

#[test]
fn deadlines_replacement_and_discarded_replies() {
    let relaxed = Task {
        can_wait: true,
        ..STRICT
    };
    // Every even tick, irrespective of wire or previous service.
    assert_eq!(Model(42).cost(STRICT, 63), None);
    assert_eq!(Model(42).cost(relaxed, 63), Some(13 * 256));
    assert_eq!(Model(106).cost(relaxed, 63), None);
    assert_eq!(Model(42).predict(23), 1);
    assert_eq!(Model(106).predict(23), 3);
    for i in 0..COUNT {
        assert_eq!(Model(i).predict(55), 3);
        assert_eq!(Model(i).predict(51), 0);
        assert!(Model(i).cost(STRICT, 0).is_none());
    }
}

#[test]
fn no_read_during_calibration_conceals_the_difference() {
    let normal = Model(106);
    let muted = Model(74);
    assert!((0..32).all(|q| normal.predict(q) == muted.predict(q)));
    assert_eq!((muted.predict(5), muted.predict(37)), (1, 0));
    assert!(normal.cost(STRICT, 0xaaa).is_some());
    assert!(muted.cost(STRICT, 0xaaa).is_none());
    let mut planner = Planner::new(STRICT);
    planner.build();
    for intervene in [false, true] {
        let attach = |m: Model| {
            planner
                .learn(4, intervene, |q, live| {
                    assert!(live.contains(m.0));
                    assert!(intervene || q < 32);
                    m.predict(q).into()
                })
                .unwrap()
        };
        let a = attach(normal);
        let b = attach(muted);
        assert!(a.belief.contains(normal.0));
        assert!(b.belief.contains(muted.0));
        assert_eq!(a.table == b.table, !intervene);
        assert_eq!(a.belief == b.belief, !intervene);
        assert_eq!(b.witness, if intervene { 21 } else { NO_WITNESS });
        assert!(muted.cost(STRICT, b.table).is_some());
        assert!(normal.cost(STRICT, a.table).is_some());
    }
}

#[test]
fn prior_is_fresh_and_missing_is_not_zero() {
    let mut planner = Planner::new(STRICT);
    planner.build();
    assert!(planner.learn(8, true, |_, _| unreachable!()).is_none());
    for reply in [2, 255, u64::MAX] {
        assert!(planner.learn(4, true, |_, _| reply).is_none());
    }
    let observed = planner.learn(4, true, |_, _| 0).unwrap();
    assert_ne!(observed.belief.known, 0);
    let cold = planner.learn(0, true, |_, _| unreachable!()).unwrap();
    assert_eq!(cold.belief, Belief::default());
    assert_eq!(cold.services, 13 * 512 * 128);
}

#[test]
fn every_possible_program_rehearses_all_inputs() {
    for table in 0..TABLES {
        assert_eq!(handler::rehearse(&handler::emit(table)), Some(table));
    }
    // Fault, omitted RAM update, missing command, infinite loop.
    for (offset, word) in [(0, 0), (13, 0x13), (14, 0x13), (15, 0x6f)] {
        let mut code = handler::emit(0xaaa);
        code[offset] = word;
        assert_eq!(handler::rehearse(&code), None);
    }
}
