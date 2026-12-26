//! Windows observation without importing a scripting runtime. Uses a single
//! bounded UIA worker per connection. Its results are facts, never element
//! handles, coordinates or document contents. The WinEvent hook is scoped to
//! the target PID and destroyed when the wait completes.
use crate::{access, transport::Event};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    cell::Cell,
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc::{self, SyncSender},
        Arc,
    },
    time::{Duration, Instant},
};
use windows::{
    core::{Interface, BOOL, PWSTR},
    Win32::{
        Foundation::{CloseHandle, HWND, LPARAM, RECT},
        Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED},
        System::{
            Com::{
                CoCreateInstance, CoInitializeEx, CoUninitialize, CLSCTX_INPROC_SERVER,
                COINIT_MULTITHREADED,
            },
            Threading::{
                OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32,
                PROCESS_QUERY_LIMITED_INFORMATION,
            },
        },
        UI::{Accessibility::*, WindowsAndMessaging::*},
    },
};

const APPS: &[&str] = &[
    "notepad",
    "excel",
    "winword",
    "powerpnt",
    "mspaint",
    "calculatorapp",
    "calculator",
    "wordpad",
    "spacedive-fixture",
];

pub fn tool() -> Value {
    json!({"name":"observe","annotations":{"title":"Check a native window","readOnlyHint":true},
        "description":"Windows native check for one named app, optionally wait locally for a visible button, tab or menu item with an exact label. Returns visibility, foreground and enabled state. Does not disclose document text or capture pixels. For other applications or content use inspect.",
        "inputSchema":{"type":"object","required":["app"],"additionalProperties":false,
          "properties":{"app":{"type":"string","enum":APPS},"control":{"type":"string","minLength":1,"maxLength":128},
             "wait_ms":{"type":"integer","minimum":0,"maximum":10000,"description":"Wait for the named window and optional control."}}}})
}

#[derive(Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct Query {
    app: String,
    control: Option<String>,
    #[serde(default)]
    pub wait_ms: u64,
}
impl Query {
    pub fn parse(v: &Value) -> Option<Self> {
        let mut q: Self = serde_json::from_value(v.clone()).ok()?;
        q.app = q
            .app
            .trim()
            .to_lowercase()
            .trim_end_matches(".exe")
            .to_owned();
        if !APPS.contains(&q.app.as_str())
            || q.wait_ms > 10000
            || q.control.as_ref().is_some_and(|v| {
                v.trim().is_empty() || v.chars().count() > 128 || v.chars().any(char::is_control)
            })
        {
            return None;
        }
        Some(q)
    }
}
struct Job {
    seq: u64,
    query: Query,
    stop: Arc<AtomicBool>,
}

pub struct Sensor {
    tx: SyncSender<Job>,
    stop: Arc<AtomicBool>,
}
impl Sensor {
    pub fn new(tx: SyncSender<Event>, client: String) -> Self {
        let (send, rx) = mpsc::sync_channel::<Job>(1);
        std::thread::spawn(move || {
            // SAFETY: COM is initialized and released on this thread only.
            // No apartment object or OS handle is returned to callers.
            if unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) }.is_err() {
                return;
            }
            let mut automation = None;
            for job in rx {
                let answer = if job.stop.load(Ordering::Relaxed) {
                    continue;
                } else {
                    scan(&job, &client, &mut automation).unwrap_or_else(|e| json!({"error":e}))
                };
                if tx.send(Event::Observed(job.seq, answer)).is_err() {
                    break;
                }
            }
            drop(automation);
            unsafe { CoUninitialize() }
        });
        Self {
            tx: send,
            stop: Arc::new(AtomicBool::new(false)),
        }
    }
    pub fn start(&mut self, seq: u64, q: Query) -> bool {
        self.stop = Arc::new(AtomicBool::new(false));
        self.tx
            .try_send(Job {
                seq,
                query: q,
                stop: Arc::clone(&self.stop),
            })
            .is_ok()
    }
    pub fn stop(&self) {
        self.stop.store(true, Ordering::Relaxed)
    }
}
impl Drop for Sensor {
    fn drop(&mut self) {
        self.stop()
    }
}

fn program(pid: u32) -> Option<String> {
    // SAFETY: query-only process access, bounded UTF-16 buffer, closed on
    // both outcomes. This never opens another process for reading memory.
    unsafe {
        let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
        let mut path = [0_u16; 4096];
        let mut n = path.len() as u32;
        let found = QueryFullProcessImageNameW(
            handle,
            PROCESS_NAME_WIN32,
            PWSTR(path.as_mut_ptr()),
            &mut n,
        );
        let _ = CloseHandle(handle);
        found.ok()?;
        let path = String::from_utf16(path.get(..n as usize)?).ok()?;
        Some(path.rsplit('\\').next()?.to_ascii_lowercase())
    }
}
#[derive(Clone, Copy, PartialEq)]
struct Target {
    hwnd: HWND,
    pid: u32,
    rect: RECT,
}

struct Search<'a> {
    program: &'a str,
    hit: Option<Target>,
    ambiguous: bool,
}
unsafe extern "system" fn each(hwnd: HWND, raw: LPARAM) -> BOOL {
    // SAFETY: EnumWindows synchronously invokes this callback with the
    // Search borrowed by find(). There is no cross-thread access to it.
    let s = unsafe { &mut *(raw.0 as *mut Search<'_>) };
    unsafe {
        if !IsWindowVisible(hwnd).as_bool()
            || IsIconic(hwnd).as_bool()
            || GetWindowTextLengthW(hwnd) == 0
            || GetWindow(hwnd, GW_OWNER).is_ok()
        {
            return true.into();
        }
        let mut pid = 0;
        GetWindowThreadProcessId(hwnd, Some(&mut pid));
        if pid == 0 || program(pid).as_deref() != Some(s.program) {
            return true.into();
        }
        let mut cloaked = 0_u32;
        let mut rect = RECT::default();
        if DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, (&mut cloaked as *mut u32).cast(), 4).is_err()
            || cloaked != 0
            || GetWindowRect(hwnd, &mut rect).is_err()
            || rect.right <= rect.left
            || rect.bottom <= rect.top
        {
            return true.into();
        }
        if s.hit.is_some() {
            s.ambiguous = true;
            return false.into();
        }
        s.hit = Some(Target { hwnd, pid, rect });
        true.into()
    }
}
fn find(name: &str) -> Result<Option<Target>, &'static str> {
    let exe = format!("{name}.exe");
    let mut search = Search {
        program: &exe,
        hit: None,
        ambiguous: false,
    };
    // SAFETY: the search record stays live on the stack for this entire call.
    let outcome = unsafe {
        EnumWindows(
            Some(each),
            LPARAM((&mut search as *mut Search<'_>) as isize),
        )
    };
    if search.ambiguous {
        return Err("multiple_windows");
    }
    outcome.map_err(|_| "window_unavailable")?;
    Ok(search.hit)
}

fn controls(
    cache: &mut Option<IUIAutomation>,
    target: Target,
    label: &str,
) -> Result<Option<bool>, &'static str> {
    // SAFETY: COM interfaces are thread-local RAII handles. We skip password
    // and off-screen controls before requesting a name. No value is read.
    unsafe {
        if cache.is_none() {
            let api: IUIAutomation = CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER)
                .map_err(|_| "uia_unavailable")?;
            let timeout = api
                .cast::<IUIAutomation2>()
                .map_err(|_| "uia_unavailable")?;
            timeout
                .SetConnectionTimeout(250)
                .map_err(|_| "uia_unavailable")?;
            timeout
                .SetTransactionTimeout(400)
                .map_err(|_| "uia_unavailable")?;
            *cache = Some(api);
        }
        let ui = cache.as_ref().ok_or("uia_unavailable")?;
        let window = ui
            .ElementFromHandle(target.hwnd)
            .map_err(|_| "window_changed")?;
        let request = ui.CreateCacheRequest().map_err(|_| "uia_unavailable")?;
        for property in [
            UIA_ProcessIdPropertyId,
            UIA_ControlTypePropertyId,
            UIA_IsPasswordPropertyId,
            UIA_IsOffscreenPropertyId,
            UIA_IsEnabledPropertyId,
            UIA_NamePropertyId,
        ] {
            request
                .AddProperty(property)
                .map_err(|_| "uia_unavailable")?;
        }
        let condition = ui.ControlViewCondition().map_err(|_| "uia_unavailable")?;
        let result = window
            .FindAllBuildCache(TreeScope_Descendants, &condition, &request)
            .map_err(|_| "incomplete_tree")?;
        let n = result.Length().map_err(|_| "incomplete_tree")?;
        if !(1..=4096).contains(&n) {
            return Err("incomplete_tree");
        }
        let mut hit = None;
        for i in 0..n {
            let c = result.GetElement(i).map_err(|_| "incomplete_tree")?;
            if c.CachedProcessId().ok() != Some(target.pid as i32)
                || !c.CachedControlType().is_ok_and(|id| {
                    [
                        UIA_ButtonControlTypeId,
                        UIA_MenuItemControlTypeId,
                        UIA_SplitButtonControlTypeId,
                        UIA_CheckBoxControlTypeId,
                        UIA_TabItemControlTypeId,
                        UIA_RadioButtonControlTypeId,
                    ]
                    .contains(&id)
                })
                || c.CachedIsPassword().map_or(true, |x| x.as_bool())
                || c.CachedIsOffscreen().map_or(true, |x| x.as_bool())
            {
                continue;
            }
            if c.CachedName().is_ok_and(|v| v == label) {
                if hit.is_some() {
                    return Err("multiple_controls");
                }
                hit = Some(
                    c.CachedIsEnabled()
                        .map_err(|_| "incomplete_tree")?
                        .as_bool(),
                )
            }
        }
        Ok(hit)
    }
}

thread_local! { static CHANGED:Cell<bool>=const { Cell::new(false) }; }
unsafe extern "system" fn changed(
    _: HWINEVENTHOOK,
    _: u32,
    _: HWND,
    _: i32,
    _: i32,
    _: u32,
    _: u32,
) {
    CHANGED.with(|v| v.set(true));
}
fn wait_change(pid: u32, timeout: Duration, stop: &AtomicBool) {
    if timeout.is_zero() {
        return;
    }
    if pid == 0 {
        std::thread::sleep(timeout.min(Duration::from_millis(75)));
        return;
    }
    // SAFETY: out-of-context hooks are delivered to this thread only.
    // They retain no event content and are unregistered before returning.
    unsafe {
        CHANGED.with(|v| v.set(false));
        let hook = SetWinEventHook(
            EVENT_OBJECT_CREATE,
            EVENT_OBJECT_VALUECHANGE,
            None,
            Some(changed),
            pid,
            0,
            WINEVENT_OUTOFCONTEXT,
        );
        let until = Instant::now() + timeout.min(Duration::from_millis(240));
        let mut msg = MSG::default();
        while Instant::now() < until && !stop.load(Ordering::Relaxed) && !CHANGED.with(Cell::get) {
            MsgWaitForMultipleObjectsEx(
                None,
                (until.saturating_duration_since(Instant::now()).as_millis() as u32).min(50),
                QS_ALLINPUT,
                MWMO_INPUTAVAILABLE,
            );
            for _ in 0..32 {
                if !PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
                    break;
                }
                let _ = TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
        if !hook.is_invalid() {
            let _ = UnhookWinEvent(hook);
        }
    }
}

fn scan(job: &Job, client: &str, cache: &mut Option<IUIAutomation>) -> Result<Value, &'static str> {
    let q = &job.query;
    let until = Instant::now() + Duration::from_millis(q.wait_ms);
    let scope = json!({"app":q.app});
    loop {
        if job.stop.load(Ordering::Relaxed) || !access::allow(client, "observe", &scope) {
            return Err("stopped_or_revoked");
        }
        let target = find(&q.app)?;
        let mut matched = false;
        let mut enabled = None;
        let mut front = false;
        if let Some(win) = target {
            if let Some(label) = &q.control {
                enabled = controls(cache, win, label)?;
            }
            matched = q.control.is_none() || enabled.is_some();
            if find(&q.app)? != Some(win) {
                return Err("window_changed");
            }
            front = unsafe { GetForegroundWindow() } == win.hwnd;
        }
        if matched || Instant::now() >= until {
            return Ok(
                json!({"visible":target.is_some(),"foreground":front,"matched":matched,"enabled":enabled,
                "timed_out":!matched && q.wait_ms>0}),
            );
        }
        wait_change(
            target.map_or(0, |t| t.pid),
            until.saturating_duration_since(Instant::now()),
            &job.stop,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn requires_a_limited_query() {
        assert!(Query::parse(&json!({"app":"Notepad.exe","control":"Save"})).is_some());
        for req in [
            json!({"app":"powershell"}),
            json!({"app":"notepad","user":"yes"}),
            json!({"app":"excel","wait_ms":10001}),
        ] {
            assert!(Query::parse(&req).is_none());
        }
    }
}
