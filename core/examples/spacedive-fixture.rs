//! A private Win32 test window. No system input, files, network or desktop switch.
//! Refuse to start unless on the harness's uniquely named non-input desktop.
#[cfg(windows)]
fn main() -> windows::core::Result<()> {
    use std::io::{self, BufRead, Write};
    use windows::{
        core::{w, HSTRING},
        Win32::{
            Foundation::HANDLE,
            System::{
                StationsAndDesktops::{GetThreadDesktop, GetUserObjectInformationW, UOI_NAME},
                Threading::GetCurrentThreadId,
            },
            UI::WindowsAndMessaging::*,
        },
    };
    // SAFETY: the desktop handle is borrowed from this thread. The buffer
    // is sized in bytes and each window has this thread as its sole owner.
    unsafe {
        let desktop = GetThreadDesktop(GetCurrentThreadId())?;
        let mut name = [0_u16; 256];
        GetUserObjectInformationW(
            HANDLE(desktop.0),
            UOI_NAME,
            Some(name.as_mut_ptr().cast()),
            512,
            None,
        )?;
        let actual =
            String::from_utf16_lossy(&name[..name.iter().position(|n| *n == 0).unwrap_or(256)]);
        if !actual.starts_with("spacedive-test-")
            || std::env::args().nth(1).as_ref() != Some(&actual)
        {
            std::process::exit(2)
        }
        let win = CreateWindowExW(
            WINDOW_EX_STYLE::default(),
            w!("Static"),
            w!("Synthetic fixture"),
            WS_CAPTION | WS_POPUP,
            80,
            80,
            640,
            250,
            None,
            None,
            None,
            None,
        )?;
        let button = CreateWindowExW(
            WINDOW_EX_STYLE::default(),
            w!("Button"),
            w!("Ready"),
            WS_CHILD | WS_VISIBLE,
            24,
            30,
            460,
            80,
            Some(win),
            None,
            None,
            None,
        )?;
        SetWindowPos(
            win,
            Some(HWND_BOTTOM),
            0,
            0,
            0,
            0,
            SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_NOMOVE | SWP_NOSIZE,
        )?;
        println!("ready");
        io::stdout().flush().unwrap();
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            for line in io::stdin().lock().lines().map_while(Result::ok) {
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let mut msg = MSG::default();
        loop {
            while PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
                let _ = TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            match rx.try_recv() {
                Ok(name) if name.len() <= 128 && !name.is_empty() => {
                    SetWindowTextW(button, &HSTRING::from(name))?;
                    println!("changed");
                    io::stdout().flush().unwrap()
                }
                Err(std::sync::mpsc::TryRecvError::Empty) => {}
                _ => break,
            }
            MsgWaitForMultipleObjectsEx(None, 10, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
        }
        DestroyWindow(win)?;
    }
    Ok(())
}

#[cfg(not(windows))]
fn main() {
    eprintln!("The Win32 fixture runs only on Windows.");
}
