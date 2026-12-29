use super::model::{Belief, Model};
use super::{plan, reflex, Planner};

#[test]
fn a_reset_produces_one_observation() {
    // Three arrivals. The first packet is held or replaced before a read.
    assert_eq!(Model(0).predict(23), 1);
    assert_eq!(Model(32).predict(23), 3);
    assert_eq!(Model(48).predict(23), 2);
    // Only a source at t=2. A wire tracking readiness can distinguish lag.
    assert_eq!(Model(12).predict(4), 1);
    assert_eq!(Model(28).predict(4), 0);
    assert_eq!(Model(28).predict(20), 0);
    assert_eq!(Model(28).predict(18), 2);
}

#[test]
fn only_real_consistent_answers_eliminate_models() {
    let mut planner = Planner::EMPTY;
    planner.populate(0);
    let all = Belief::MAX;
    let queued = planner.condition(all, 23, 1);
    assert_eq!(queued.count_ones(), 32);
    assert_ne!(planner.condition(all, 19, 2), 0);
    assert_eq!(planner.condition(queued, 19, 2), 0);
    assert_eq!(planner.condition(all, 23, u64::MAX), 0);
    assert_eq!(planner.learn(4, false, |_, _| 255), None);
    assert_eq!(planner.learn(4, false, |_, _| 2), None);
    assert_eq!(planner.learn(5, false, |_, _| unreachable!()), None);
    let unobserved = planner.learn(0, false, |_, _| unreachable!()).unwrap();
    assert_eq!(unobserved.live, all);
    assert_eq!(unobserved.table, 0xffff);
    assert_eq!(planner.learn(4, false, |_, _| 0).unwrap().live & 1, 1);
}

#[test]
fn an_extra_question_can_make_the_first_one_useful() {
    let mut planner = Planner::EMPTY;
    let all = Belief::MAX;
    for slack in [0, 1, 0] {
        planner.populate(slack);
        let once = planner.decide(all, 1);
        assert_eq!(once.question == plan::STOP, slack == 0);
        let twice = planner.decide(all, 2);
        assert!(twice.services < once.services);
        let full = planner.decide(all, plan::LIMIT);
        assert!(full.services < twice.services);
        assert_eq!(planner.decide(all, 1), once);
    }
}

#[test]
fn retention_changes_the_decision_only_when_service_can_wait() {
    let mut planner = Planner::EMPTY;
    for slack in [0, 1] {
        planner.populate(slack);
        let mut attach = |m: Model| {
            let mut log = Vec::new();
            let chosen = planner
                .learn(4, false, |q, live| {
                    assert_ne!(live & (1 << m.0), 0);
                    let reply = m.predict(q);
                    log.push((q, reply));
                    reply.into()
                })
                .unwrap();
            assert_ne!(chosen.live & (1 << m.0), 0);
            assert!(chosen.live.count_ones() > 1);
            (log, chosen.table)
        };
        let queue = attach(Model(12));
        let slot = attach(Model(44));
        assert_eq!(queue.0 == slot.0, slack == 0);
        assert_eq!(queue.1 == slot.1, slack == 0);
    }
}

#[test]
fn a_fault_or_a_missing_effect_blocks_the_proposal() {
    let original = reflex::emit(0x8001);
    assert!(!reflex::check(&original, 0x8000));
    for (i, word) in [(0, 0), (5, 0x13), (12, 0x13), (13, 0x6f)] {
        let mut broken = original;
        broken[i] = word;
        assert!(!reflex::check(&broken, 0x8001));
    }
}

#[test]
fn every_immediate_and_history_transition() {
    for table in 0..=u16::MAX {
        assert!(reflex::check(&reflex::emit(table), table), "{table:#06x}");
    }
}
