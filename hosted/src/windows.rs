//! A borderless GDI surface on the Philips monitor, or the primary desktop.
use crate::{panel::paint_panel, Result};
use std::{
    io,
    mem::size_of,
    ptr::{null, null_mut},
};
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*, Graphics::Gdi::*, System::LibraryLoader::GetModuleHandleW,
        UI::WindowsAndMessaging::*,
    },
};

#[derive(Default)]
struct Output {
    bounds: RECT,
    philips: bool,
}

unsafe extern "system" fn monitor(id: HMONITOR, _: HDC, _: *mut RECT, data: LPARAM) -> i32 {
    let mut info = MONITORINFOEXW::default();
    info.monitorInfo.cbSize = size_of::<MONITORINFOEXW>() as u32;
    if GetMonitorInfoW(id, &mut info.monitorInfo) == 0 {
        return 1;
    }
    let out = &mut *(data as *mut Output);
    let mut device = DISPLAY_DEVICEW {
        cb: size_of::<DISPLAY_DEVICEW>() as u32,
        ..Default::default()
    };
    let mut i = 0;
    while EnumDisplayDevicesW(info.szDevice.as_ptr(), i, &mut device, 0) != 0 {
        if String::from_utf16_lossy(&device.DeviceID)
            .to_ascii_uppercase()
            .contains("PHLC0D2")
        {
            out.philips = true;
            out.bounds = info.monitorInfo.rcMonitor;
            return 0;
        }
        i += 1;
    }
    if info.monitorInfo.dwFlags & MONITORINFOF_PRIMARY != 0 {
        out.bounds = info.monitorInfo.rcMonitor;
    }
    1
}

struct Frame {
    pixels: Vec<u32>,
    width: u32,
    height: u32,
    painted: bool,
}
unsafe extern "system" fn procedure(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    let frame = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *mut Frame;
    match msg {
        WM_PAINT if !frame.is_null() => {
            let mut paint = PAINTSTRUCT::default();
            let dc = BeginPaint(hwnd, &mut paint);
            let f = &mut *frame;
            let info = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: f.width as i32,
                    biHeight: -(f.height as i32),
                    biPlanes: 1,
                    biBitCount: 32,
                    ..Default::default()
                },
                ..Default::default()
            };
            f.painted = SetDIBitsToDevice(
                dc,
                0,
                0,
                f.width,
                f.height,
                0,
                0,
                0,
                f.height,
                f.pixels.as_ptr().cast(),
                &info,
                DIB_RGB_COLORS,
            ) == f.height as i32;
            EndPaint(hwnd, &paint);
            0
        }
        WM_DESTROY => {
            PostQuitMessage(0);
            0
        }
        WM_DISPLAYCHANGE => {
            DestroyWindow(hwnd);
            0
        }
        _ => DefWindowProcW(hwnd, msg, wp, lp),
    }
}

pub fn show(mut sum: impl FnMut(u64) -> Result<u64>, once: bool) -> Result<()> {
    unsafe {
        SetProcessDPIAware();
        let mut out = Output::default();
        EnumDisplayMonitors(
            null_mut(),
            null(),
            Some(monitor),
            (&mut out as *mut Output) as isize,
        );
        let r = out.bounds;
        let (width, height) = ((r.right - r.left) as u32, (r.bottom - r.top) as u32);
        if !(640..=16384).contains(&width) || !(480..=16384).contains(&height) {
            return Err("no suitable desktop monitor".into());
        }
        println!(
            "Display {}  {width} x {height}",
            if out.philips { "PHL 273V5" } else { "primary" }
        );
        let mut frame = Frame {
            pixels: vec![0; (width * height) as usize],
            width,
            height,
            painted: false,
        };
        let class = WNDCLASSW {
            lpfnWndProc: Some(procedure),
            hInstance: GetModuleHandleW(null()),
            lpszClassName: w!("PositronPanel"),
            hCursor: LoadCursorW(null_mut(), IDC_ARROW),
            ..Default::default()
        };
        if RegisterClassW(&class) == 0 {
            return Err(io::Error::last_os_error().into());
        }
        let hwnd = CreateWindowExW(
            0,
            class.lpszClassName,
            w!("Positron"),
            WS_POPUP,
            r.left,
            r.top,
            width as i32,
            height as i32,
            null_mut(),
            null_mut(),
            class.hInstance,
            null(),
        );
        if hwnd.is_null() {
            return Err(io::Error::last_os_error().into());
        }
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, (&mut frame as *mut Frame) as isize);
        let result = (|| -> Result<()> {
            let mut n = 100;
            loop {
                let value = sum(n)?;
                paint_panel(
                    frame.pixels.as_mut_ptr(),
                    width,
                    height,
                    width,
                    1,
                    7,
                    value,
                    out.philips as u32,
                    n as u32,
                );
                ShowWindow(hwnd, if once { SW_SHOWNOACTIVATE } else { SW_SHOW });
                InvalidateRect(hwnd, null(), 0);
                UpdateWindow(hwnd);
                if !frame.painted {
                    return Err("could not present framebuffer".into());
                }
                if once {
                    // Exercise the same message path without taking keyboard focus.
                    let key = if n == 100 { 32 } else { 27 };
                    if PostMessageW(hwnd, WM_KEYDOWN, key, 0) == 0 {
                        return Err(io::Error::last_os_error().into());
                    }
                }
                let mut msg = MSG::default();
                loop {
                    match GetMessageW(&mut msg, null_mut(), 0, 0) {
                        -1 => return Err(io::Error::last_os_error().into()),
                        0 => return Ok(()),
                        _ => {}
                    }
                    if msg.message == WM_KEYDOWN {
                        match msg.wParam {
                            27 => return Ok(()),
                            32 => {
                                n = n % 100000 + 1;
                                break;
                            }
                            _ => {}
                        }
                    }
                    DispatchMessageW(&msg);
                }
            }
        })();
        if IsWindow(hwnd) != 0 {
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
            DestroyWindow(hwnd);
        }
        result
    }
}
