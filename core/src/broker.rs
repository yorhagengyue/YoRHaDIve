//! One local runtime per Windows logon, desktop and installation. Only a
//! client of this exact executable may speak its private protocol. Two
//! one-way named pipes permit cancellation during a long provider call.
//! A disconnect can never fall back to a second execution.
use crate::{access, serve, VERSION};
use interprocess::{
    local_socket::{
        prelude::*, ConnectOptions, GenericNamespaced, Listener, ListenerNonblockingMode,
        ListenerOptions, Stream,
    },
    os::windows::{local_socket::ListenerOptionsExt, security_descriptor::SecurityDescriptor},
    ConnectWaitMode,
};
use std::{
    collections::hash_map::DefaultHasher,
    hash::{Hash, Hasher},
    io::{self, Read, Write},
    os::windows::process::CommandExt,
    process::{self, Command, Stdio},
    thread,
    time::{Duration, Instant},
};
use windows::{
    core::PWSTR,
    Win32::{
        Foundation::{CloseHandle, HANDLE},
        Security::{
            GetTokenInformation, TokenElevation, TokenStatistics, TOKEN_ELEVATION, TOKEN_QUERY,
            TOKEN_STATISTICS,
        },
        System::{
            RemoteDesktop::ProcessIdToSessionId,
            StationsAndDesktops::{
                GetProcessWindowStation, GetThreadDesktop, GetUserObjectInformationW, UOI_NAME,
            },
            Threading::{
                GetCurrentThreadId, OpenProcess, OpenProcessToken, QueryFullProcessImageNameW,
                PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
            },
        },
    },
};

const CAP: usize = 24;
const ACK: u8 = 0xa1;
const MAX_CONNECT: Duration = Duration::from_millis(1500);

struct Handle(HANDLE);
impl Drop for Handle {
    fn drop(&mut self) {
        // SAFETY: only owned handles returned by OpenProcess/OpenProcessToken.
        let _ = unsafe { CloseHandle(self.0) };
    }
}
#[derive(Hash, PartialEq, Eq)]
struct Origin {
    image: Vec<u16>,
    session: u32,
    logon: (u32, i32),
    elevated: u32,
}
fn identity(pid: u32) -> Option<Origin> {
    // SAFETY: local read-only queries into fixed-size stack objects. The
    // process handle pins the identity during all checks. No remote memory.
    unsafe {
        let process = Handle(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?);
        let mut image = vec![0_u16; 32768];
        let mut n = image.len() as u32;
        QueryFullProcessImageNameW(
            process.0,
            PROCESS_NAME_WIN32,
            PWSTR(image.as_mut_ptr()),
            &mut n,
        )
        .ok()?;
        image.truncate(n as usize);
        let mut token = HANDLE::default();
        OpenProcessToken(process.0, TOKEN_QUERY, &mut token).ok()?;
        let token = Handle(token);
        let mut session = 0;
        ProcessIdToSessionId(pid, &mut session).ok()?;
        let mut stats = TOKEN_STATISTICS::default();
        let mut elevation = TOKEN_ELEVATION::default();
        GetTokenInformation(
            token.0,
            TokenStatistics,
            Some((&mut stats as *mut TOKEN_STATISTICS).cast()),
            size_of_val(&stats) as u32,
            &mut n,
        )
        .ok()?;
        GetTokenInformation(
            token.0,
            TokenElevation,
            Some((&mut elevation as *mut TOKEN_ELEVATION).cast()),
            size_of_val(&elevation) as u32,
            &mut n,
        )
        .ok()?;
        Some(Origin {
            image,
            session,
            logon: (
                stats.AuthenticationId.LowPart,
                stats.AuthenticationId.HighPart,
            ),
            elevated: elevation.TokenIsElevated,
        })
    }
}
fn endpoint() -> io::Result<String> {
    let mut hash = DefaultHasher::new();
    let origin = identity(process::id()).ok_or_else(|| io::Error::other("No local identity"))?;
    origin.hash(&mut hash);
    VERSION.hash(&mut hash);
    crate::adaptive().hash(&mut hash);
    access::home()
        .ok_or_else(|| io::Error::other("No profile"))?
        .hash(&mut hash);
    // Same image and user, but different input desktops must never share.
    // SAFETY: these handles are borrowed from the calling process/thread.
    unsafe {
        for object in [
            HANDLE(GetProcessWindowStation()?.0),
            HANDLE(GetThreadDesktop(GetCurrentThreadId())?.0),
        ] {
            let mut name = [0_u16; 512];
            GetUserObjectInformationW(
                object,
                UOI_NAME,
                Some(name.as_mut_ptr().cast()),
                1024,
                None,
            )?;
            name.hash(&mut hash);
        }
    }
    // Routing key only. Security depends on pipe ACL and kernel-verified
    // process identity, not on the secrecy or uniqueness of a hash.
    Ok(format!("spacedive-{:016x}", hash.finish()))
}
fn peer(pipe: &Stream) -> io::Result<u32> {
    let id = pipe.peer_creds()?.pid().ok_or_else(denied)?;
    if id == 0
        || id == process::id()
        || identity(id).is_none_or(|v| Some(v) != identity(process::id()))
    {
        return Err(denied());
    }
    Ok(id)
}
fn denied() -> io::Error {
    io::ErrorKind::PermissionDenied.into()
}
fn listen(name: &str) -> io::Result<Listener> {
    // Owner-only DACL. Local socket listeners also reject remote clients.
    let descriptor = SecurityDescriptor::deserialize(widestring::u16cstr!("D:P(A;;GA;;;OW)"))?;
    ListenerOptions::new()
        .name(name.to_ns_name::<GenericNamespaced>()?)
        .security_descriptor(descriptor)
        .nonblocking(ListenerNonblockingMode::Accept)
        .create_sync()
}
fn connect(name: &str) -> io::Result<Stream> {
    ConnectOptions::new()
        .name(name.to_ns_name::<GenericNamespaced>()?)
        .wait_mode(ConnectWaitMode::Timeout(Duration::from_millis(80)))
        .connect_sync()
}
fn reply_name(base: &str, pid: u32) -> String {
    format!("{base}-reply-{pid}")
}
fn launch() -> io::Result<()> {
    let exe = std::env::current_exe()?;
    let root = exe.parent().ok_or_else(denied)?;
    // The host may immediately rename or delete its project after exit.
    // Never leave the broker holding that directory while serving peers.
    let mut cmd = Command::new(&exe);
    cmd.current_dir(root)
        .arg("--engine")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(0x08000000);
    // Never let one host's API keys, Python path or private environment
    // become ambient state for another host.
    cmd.env_clear();
    for key in [
        "SystemRoot",
        "WINDIR",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "ProgramData",
        "ProgramFiles",
        "ProgramFiles(x86)",
        "ProgramW6432",
        "SystemDrive",
        "TEMP",
        "TMP",
        "USERNAME",
        "USERDOMAIN",
        "COMSPEC",
        "SPACEDIVE_ROUTE",
    ] {
        if let Some(v) = std::env::var_os(key) {
            cmd.env(key, v);
        }
    }
    if let Some(sys) = std::env::var_os("SystemRoot") {
        cmd.env("PATH", std::path::PathBuf::from(sys).join("System32"));
    }
    let _child = cmd.spawn()?;
    Ok(())
}
fn pair(client: &str) -> io::Result<(Stream, Stream)> {
    let name = endpoint()?;
    let deadline = Instant::now() + MAX_CONNECT;
    let listener = listen(&reply_name(&name, process::id()))?;
    let mut started = false;
    let mut up = loop {
        match connect(&name) {
            Ok(p) => break p,
            Err(e) if Instant::now() >= deadline => return Err(e),
            Err(_) if !started => {
                launch()?;
                started = true
            }
            Err(_) => thread::sleep(Duration::from_millis(8)),
        }
    };
    let expected = peer(&up)?;
    let index = access::CLIENTS
        .iter()
        .position(|s| *s == client)
        .ok_or_else(denied)?;
    up.write_all(&[index as u8])?;
    let mut down = loop {
        match listener.accept() {
            Ok(p) => break p,
            Err(e) if e.kind() == io::ErrorKind::WouldBlock && Instant::now() < deadline => {
                thread::sleep(Duration::from_millis(3))
            }
            Err(e) => return Err(e),
        }
    };
    if peer(&down)? != expected {
        return Err(denied());
    }
    let mut b = [0_u8; 1];
    down.read_exact(&mut b)?;
    if b[0] != ACK {
        return Err(denied());
    }
    Ok((up, down))
}

pub fn proxy(client: &str, strict: bool) -> io::Result<bool> {
    let (mut up, mut down) = match pair(client) {
        Ok(pair) => pair,
        Err(e) if strict => return Err(e),
        Err(_) => return Ok(false), // no user request has been read at this point
    };
    thread::spawn(move || {
        let _ = io::copy(&mut io::stdin().lock(), &mut up);
    });
    let mut out = io::LineWriter::new(io::stdout().lock());
    io::copy(&mut down, &mut out)?;
    out.flush()?;
    Ok(true)
}

fn session(name: &str, mut up: Stream) -> io::Result<()> {
    let pid = peer(&up)?;
    let mut b = [0_u8; 1];
    up.read_exact(&mut b)?;
    let client = access::CLIENTS.get(b[0] as usize).ok_or_else(denied)?;
    let mut down = connect(&reply_name(name, pid))?;
    if peer(&down)? != pid {
        return Err(denied());
    }
    down.write_all(&[ACK])?;
    serve(up, down, None, client.to_string(), true)
}

pub fn run() -> io::Result<()> {
    let name = endpoint()?;
    let listener = listen(&name)?;
    let mut tasks: Vec<thread::JoinHandle<()>> = Vec::new();
    let mut empty = Instant::now() + Duration::from_secs(5);
    loop {
        tasks.retain(|task| !task.is_finished());
        if tasks.is_empty() && Instant::now() >= empty {
            return Ok(());
        }
        if !tasks.is_empty() {
            empty = Instant::now() + Duration::from_millis(400)
        }
        match listener.accept() {
            Ok(pipe) if tasks.len() < CAP => {
                let scope = name.clone();
                tasks.push(thread::spawn(move || {
                    let _ = session(&scope, pipe);
                }))
            }
            Ok(_) => {}
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                thread::sleep(Duration::from_millis(10))
            }
            Err(e) => return Err(e),
        }
    }
}
