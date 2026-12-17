#[path = "../../gate/x86/panel.rs"]
mod panel;

#[test]
fn padding_and_channel_order_survive_both_profiles() {
    for (format, expected) in [(0, 0x211507), (1, 0x071521)] {
        let mut pixels = vec![u32::MAX; 645 * 480 + 1];
        for stage in [0, 1, 6, 7] {
            unsafe {
                panel::paint_panel(
                    pixels.as_mut_ptr(),
                    640,
                    480,
                    645,
                    format,
                    stage,
                    u64::MAX,
                    1,
                    2,
                );
            }
            assert_eq!(pixels[0], expected);
            assert_ne!(pixels[40 * 645 + 20], expected);
            assert!(pixels
                .chunks_exact(645)
                .all(|row| row[640..].iter().all(|&c| c == u32::MAX)));
            assert_eq!(pixels.last(), Some(&u32::MAX));
        }
    }
}

#[test]
fn invalid_modes_do_not_touch_memory() {
    let mut pixels = vec![0; 640 * 480];
    for (width, pitch, format) in [
        (639, 640, 0),
        (640, 639, 0),
        (640, 640, 2),
        (640, u32::MAX, 0),
    ] {
        unsafe {
            panel::paint_panel(pixels.as_mut_ptr(), width, 480, pitch, format, 6, 43, 0, 1);
        }
    }
    assert!(pixels.iter().all(|&p| p == 0));
}
