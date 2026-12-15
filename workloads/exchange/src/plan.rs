//! Compile an untrusted order to bounded copies and reads. Indices into the
//! first N tiles denote the frame. The following SLOTS denote saved originals.
pub const N: usize = 32;
pub const SLOTS: usize = 2;
pub type Order = [u8; N];
pub type Layout = [[u8; 2]; N];

#[derive(Clone, Copy, Default)]
pub struct Step {
    pub dst: u8,
    pub save: u8, // zero or N + slot
    pub left: u8,
    pub right: u8,
}

#[derive(Clone, Copy)]
pub struct Plan {
    pub steps: [Step; N],
    pub peak: usize,
    pub copies: usize,
}

pub fn compile(layout: &Layout, order: Order) -> Option<Plan> {
    let mut left = [0u8; N];
    for pair in layout {
        for &i in pair {
            *left.get_mut(i as usize)? += 1;
        }
    }
    let mut slots = [None; SLOTS];
    let mut location = core::array::from_fn::<_, N, _>(|i| i as u8);
    let mut seen = [false; N];
    let mut plan = Plan {
        steps: [Step::default(); N],
        peak: 0,
        copies: 0,
    };
    for (step, dst) in plan.steps.iter_mut().zip(order) {
        let d = dst as usize;
        if *seen.get(d)? {
            return None;
        }
        seen[d] = true;
        let [a, b] = layout[d].map(usize::from);
        left[a] -= 1;
        left[b] -= 1;
        // Freeze sources before reusing a dying slot. The executor reads
        // both operands of each lane before saving or overwriting that lane.
        *step = Step {
            dst,
            save: 0,
            left: location[a],
            right: location[b],
        };
        for slot in &mut slots {
            if slot.is_some_and(|i| left[i] == 0) {
                *slot = None;
            }
        }
        if left[d] != 0 {
            let slot = slots.iter().position(Option::is_none)?;
            slots[slot] = Some(d);
            step.save = (N + slot) as u8;
            location[d] = step.save;
            plan.copies += 1;
            plan.peak = plan.peak.max(slots.iter().flatten().count());
        }
    }
    Some(plan)
}
