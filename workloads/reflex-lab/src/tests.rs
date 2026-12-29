use crate::learn::{learn, Strategy, GAPS, LIMIT};
use crate::pad::{check, repair, Counts, Failure, Model, Proposal, SNAPSHOT_BYTES};
use crate::sim::{Clock, Device, Machine, Stop, CODE, IO, RAM};

#[derive(Clone, Copy)]
struct Disabled;
impl Device for Disabled {
    fn read(&mut self, _: u64, _: usize) -> Option<u64> {
        None
    }
    fn write(&mut self, _: u64, _: usize, _: u64) -> Option<()> {
        None
    }
}

const END: u32 = 0x00100073;

#[test]
fn sparse_memory_has_no_fallthrough() {
    for (ins, cause, value) in [
        (0xffff_ffff, 2, 0xffff_ffff), // illegal
        (0x0000_0073, 8, 0),           // ecall
        (0x0005_4283, 5, IO),          // lbu t0,0(a0)
        (0x0005_0023, 7, IO),          // sb zero,0(a0)
        (0x0045_a283, 5, RAM + 4),     // lw t0,4(a1)
        (0x0005_b023, 7, RAM),         // sd zero,0(a1)
        (0x0015_9283, 4, RAM + 1),     // lh t0,1(a1)
        (0x0005_90a3, 6, RAM + 1),     // sh zero,1(a1)
        (0x0005_8067, 1, RAM),         // jr a1
    ] {
        let code = [ins, END];
        let mut machine = Machine::new(&code, [42; 4], Disabled);
        let pc = if cause == 1 { RAM } else { CODE };
        assert_eq!(
            machine.interrupt(0, 3),
            Err(Stop::Trap { pc, cause, value })
        );
        assert_eq!(machine.ram, [42; 4]);
    }
    let mut spin = Machine::new(&[0x6f], [], Disabled);
    assert_eq!(spin.interrupt(0, 32), Err(Stop::Budget { pc: CODE }));
}

#[test]
fn forks_have_private_ram_and_identical_starting_events() {
    // lbu t0,0(a1) / add t0,t0,a2 / sb t0,0(a1)
    let code = [0x0005c283, 0x00c282b3, 0x00558023, END];
    let mut one = Machine::new(&code, [5], Disabled);
    assert_eq!(one.interrupt(10, 4), Ok(4));
    let mut two = one;
    two.interrupt(2, 4).unwrap();
    one.interrupt(1, 4).unwrap();
    assert_eq!((one.ram, two.ram), ([16], [17]));
    let mut clock = Clock::<u8, 3>::EMPTY;
    clock.after(4, 1).unwrap();
    clock.after(1, 2).unwrap();
    clock.after(4, 3).unwrap();
    assert_eq!(clock.after(0, 4), None);
    let mut fork = clock;
    assert_eq!(fork.pop(), Some(2));
    assert_eq!(fork.now(), 1);
    assert_eq!(fork.after(u32::MAX, 4), None);
    fork.after(3, 4).unwrap();
    assert_eq!(
        [fork.pop(), fork.pop(), fork.pop(), fork.pop()],
        [Some(1), Some(3), Some(4), None]
    );
    assert_eq!(clock.now(), 0);
    assert_eq!(clock.pop(), Some(2));
}

#[test]
fn boundaries_are_observed_and_contradictions_survive() {
    for strategy in [Strategy::Split, Strategy::Predict] {
        for seed in 0..256_u32 {
            let mut truth = [0; GAPS];
            let mut state = seed;
            for delay in &mut truth {
                state = state.wrapping_mul(1664525).wrapping_add(1013904223);
                *delay = (state >> 29) as u8;
            }
            let mut seen = [[false; LIMIT as usize]; GAPS];
            let fit = learn(strategy, |gap, tick| {
                let i = gap as usize;
                assert!(!seen[i][tick as usize]);
                seen[i][tick as usize] = true;
                truth[i] <= tick
            });
            assert_eq!(fit.delays, Some(truth));
            assert_eq!(fit.revision != 0, !truth.is_sorted());
            for (i, &age) in truth.iter().enumerate() {
                assert!(seen[i][age as usize]);
                if age > 0 {
                    assert!(seen[i][age as usize - 1]);
                }
            }
        }
        for bad in 0..GAPS {
            assert_eq!(learn(strategy, |gap, _| gap as usize != bad).delays, None);
        }
    }
}

#[test]
fn a_halted_program_is_not_necessarily_a_good_reflex() {
    let model = Model::from_sample([0; 16], [1, 32, 32, 0, 3]).unwrap();
    let mut counts = Counts::default();
    assert_eq!(
        check(&[END], [0; 16], &model, &mut counts),
        Err(Failure::MissingOutput)
    );
    let proposal = Proposal::default();
    let bad = check(&proposal.emit(&model), proposal.delays, &model, &mut counts)
        .unwrap()
        .unwrap();
    assert_eq!(
        (bad.gap, bad.damage, bad.actual, bad.expected),
        (0, 1, 8, 9)
    );
    let mut fixed = repair(&model).unwrap().candidate.emit(&model);
    fixed[0] = 0x6f;
    assert_eq!(
        check(&fixed, [0; 16], &model, &mut counts),
        Err(Failure::Cpu(Stop::Budget { pc: CODE }))
    );
    const { assert!(SNAPSHOT_BYTES <= 64) };
}

#[test]
fn repairs_cover_every_plateau_and_single_byte_corruption() {
    let delays = core::array::from_fn(|i| if i % 2 == 0 { 7 } else { 0 });
    for sample in [[1, 8, 8, 0, 17], [1, 32, 32, 0, 3], [1, 64, 64, 0, 255]] {
        let m = Model::from_sample(delays, sample).unwrap();
        let search = repair(&m).unwrap();
        assert_eq!(search.repairs, 21);
        assert_eq!(search.candidate.delays, delays);
        let mut counts = Counts::default();
        assert_eq!(check(&search.code, delays, &m, &mut counts), Ok(None));
        assert_eq!((counts.edges, counts.forks), (16, 96));
    }
    for sample in [
        [0, 8, 8, 0, 17],
        [1, 7, 8, 0, 17],
        [1, 8, 8, 1, 17],
        [1, 8, 8, 0, 0],
        [1, 2, 2, 0, 4],
    ] {
        assert!(Model::from_sample(delays, sample).is_none());
    }
    assert!(Model::from_sample([8; 16], [1, 8, 8, 0, 17]).is_none());
}

#[test]
fn boundary_checks_cover_transitions_but_can_miss_interior_changes() {
    use crate::learn::boundaries;
    assert_eq!(boundaries(&[0; 16]), 0x8001);
    let mut table = [1; 16];
    table[6..].fill(3);
    assert_eq!(boundaries(&table), 0x8061);
    assert_eq!(boundaries(&core::array::from_fn(|i| (i % 2) as u8)), 0xffff);
}

#[test]
fn bad_effects_never_escape_a_trial() {
    let m = Model::from_sample([0; 16], [1, 32, 32, 0, 3]).unwrap();
    for (word, cause, addr) in [
        (0x00154283, 5, IO + 1),  // completion status before ready
        (0x00050023, 7, IO),      // overwrite the gap
        (0x02052423, 7, IO + 40), // wrong command width
    ] {
        let outcome = check(&[word, END], [0; 16], &m, &mut Counts::default());
        assert_eq!(
            outcome,
            Err(Failure::Cpu(Stop::Trap {
                pc: CODE,
                cause,
                value: addr
            }))
        );
    }
    let duplicate = [0x02050423, 0x02050423, END]; // sb zero,40(a0) twice
    assert_eq!(
        check(&duplicate, [0; 16], &m, &mut Counts::default()),
        Err(Failure::Cpu(Stop::Trap {
            pc: CODE + 4,
            cause: 7,
            value: IO + 40
        }))
    );
}

#[test]
fn held_out_byte_values_and_fault_combinations() {
    // Independent of Pad's fault generation. Only the five bytes sampled
    // by the operator are visible at completion.
    struct Reply([u8; 5], Option<u8>);
    impl Device for Reply {
        fn read(&mut self, offset: u64, width: usize) -> Option<u64> {
            assert_eq!(width, 1);
            Some(self.0[(offset - 1) as usize].into())
        }
        fn write(&mut self, offset: u64, width: usize, value: u64) -> Option<()> {
            assert_eq!((offset, width), (40, 1));
            assert!(self.1.replace(value as u8).is_none());
            Some(())
        }
    }

    for good in [[1, 32, 32, 0, 3], [1, 8, 8, 0, 17], [1, 64, 64, 0, 255]] {
        let model = Model::from_sample([0; 16], good).unwrap();
        let found = repair(&model).unwrap();
        let run = |bytes| {
            let mut vm = Machine::new(&found.code, [0; 16], Reply(bytes, None));
            vm.interrupt(1, 32).unwrap();
            assert_eq!(vm.device.1, Some(if bytes == good { 8 } else { 9 }));
        };
        for i in 0..5 {
            for byte in 0..=u8::MAX {
                let mut input = good;
                input[i] = byte;
                run(input);
            }
        }
        for mask in 0..32 {
            run(core::array::from_fn(|i| good[i] ^ (mask >> i & 1)));
        }
    }
}

#[test]
fn single_bit_probes_cannot_distinguish_a_combined_status_and_length_check() {
    use crate::pad::check_cases;
    let model = Model::from_sample([1; 16], [1, 32, 32, 0, 3]).unwrap();
    let mut code = repair(&model).unwrap().code;
    // lbu t1,1(a0) / lbu t0,2(a0) / xor t0,t0,t1 / xori t0,t0,33 / nop
    code[6..11].copy_from_slice(&[0x00154303, 0x00254283, 0x0062c2b3, 0x0212c293, 0x13]);
    let run = |mask, distance| {
        check_cases(
            &code,
            [1; 16],
            &model,
            &mut Counts::default(),
            mask,
            distance,
        )
        .unwrap()
    };
    for bit in 0..8 {
        assert_eq!(run(1 << bit, None), None);
    }
    let bad = run(1, Some(1)).unwrap();
    assert_eq!(
        (bad.gap, bad.damage, bad.actual, bad.expected),
        (0, 1, 8, 9)
    );
    assert_eq!(run(1, Some(2)), None);
}
