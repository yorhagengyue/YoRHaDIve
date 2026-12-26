//! Local macOS installer backend. No shell, client executable, third-party
//! MCP server or provider configuration command is ever executed.
#![forbid(unsafe_code)]
mod files;
mod settings;

use files::{commit, fingerprint, mkdir, read, safe, Edit};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    env, fs,
    io::{self, Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};

#[derive(Debug)]
struct Error(&'static str);

type Result<T> = std::result::Result<T, Error>;

impl From<io::Error> for Error {
    fn from(_: io::Error) -> Self {
        Error("file_or_process_error")
    }
}

fn ensure(ok: bool, code: &'static str) -> Result<()> {
    if ok {
        Ok(())
    } else {
        Err(Error(code))
    }
}

const CLIENTS: [&str; 4] = ["codex", "claude", "claude-desktop", "cursor"];
const SKILL: &str = include_str!("../SKILL.md");
const APP: &str = "Spacedive.app";

fn core(app: &Path) -> PathBuf {
    app.join("Contents/MacOS/spacedive-core")
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Record {
    client: String,
    command: String,
    config: PathBuf,
    skill: Option<PathBuf>,
    route: String,
    had_group: bool,
    created: bool,
}

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Receipt {
    bundle: String,
    links: BTreeMap<String, Record>,
}

struct Profile {
    home: PathBuf,
    codex: PathBuf,
    claude: PathBuf,
    claude_config: PathBuf,
    global: bool,
}

impl Profile {
    fn new(
        home: PathBuf,
        codex: Option<PathBuf>,
        claude: Option<PathBuf>,
        global: bool,
    ) -> Result<Self> {
        safe(&home)?;
        ensure(home.parent().is_some() && home.is_dir(), "invalid_home")?;
        let claude_config = claude.as_ref().unwrap_or(&home).join(".claude.json");
        let codex = codex.unwrap_or_else(|| home.join(".codex"));
        let claude = claude.unwrap_or_else(|| home.join(".claude"));
        for p in [&codex, &claude, &claude_config] {
            ensure(
                p.starts_with(&home)
                    && p != &home
                    && !p.components().any(|c| c == std::path::Component::ParentDir),
                "unsupported_profile",
            )?;
        }
        Ok(Self {
            home,
            codex,
            claude,
            claude_config,
            global,
        })
    }
    fn installed(&self) -> PathBuf {
        self.home.join("Applications").join(APP)
    }
    fn receipt(&self) -> PathBuf {
        self.home
            .join("Library/Application Support/Spacedive/mac-links-v3.json")
    }
    fn load(&self) -> Result<(Option<Vec<u8>>, Receipt)> {
        let raw = read(&self.receipt())?;
        let state = match &raw {
            Some(data) => {
                serde_json::from_slice::<Receipt>(data).map_err(|_| Error("bad_receipt"))?
            }
            None => Receipt::default(),
        };
        ensure(
            state.links.keys().all(|s| CLIENTS.contains(&s.as_str())),
            "bad_receipt",
        )?;
        Ok((raw, state))
    }
    fn config(&self, id: &str) -> Result<PathBuf> {
        Ok(match id {
            "codex" => self.codex.join("config.toml"),
            "claude" => self.claude_config.clone(),
            "claude-desktop" => self
                .home
                .join("Library/Application Support/Claude/claude_desktop_config.json"),
            "cursor" => self.home.join(".cursor/mcp.json"),
            _ => return Err(Error("unknown_client")),
        })
    }
    fn skill(&self, id: &str) -> Option<PathBuf> {
        let dir = match id {
            "codex" => self.codex.clone(),
            "claude" => self.claude.clone(),
            "cursor" => self.home.join(".cursor"),
            _ => return None,
        };
        Some(dir.join("skills/spacedive-desktop/SKILL.md"))
    }
    fn detected(&self, id: &str) -> bool {
        let Ok(file) = self.config(id) else {
            return false;
        };
        let (folder, app) = match id {
            "codex" => (self.codex.clone(), "Codex.app"),
            "claude" => (self.claude.clone(), ""),
            "claude-desktop" => (file.parent().unwrap().to_path_buf(), "Claude.app"),
            "cursor" => (self.home.join(".cursor"), "Cursor.app"),
            _ => return false,
        };
        file.is_file()
            || folder.is_dir()
            || (!app.is_empty()
                && (self.home.join("Applications").join(app).is_dir()
                    || (self.global && Path::new("/Applications").join(app).is_dir())))
            || (id != "claude-desktop"
                && (self.home.join(".local/bin").join(id).is_file()
                    || (self.global
                        && ["/opt/homebrew/bin", "/usr/local/bin"]
                            .iter()
                            .any(|p| Path::new(p).join(id).is_file()))))
    }
    fn plan(
        &self,
        id: &str,
        previous: Option<&Record>,
        route: Option<&str>,
    ) -> Result<(Vec<Edit>, Option<Record>)> {
        let config = self.config(id)?;
        let command = core(&self.installed())
            .to_str()
            .ok_or(Error("invalid_path"))?
            .to_string();
        let before = read(&config)?;
        let mut base = before.clone();
        let mut changes = vec![];
        let path = self.skill(id);
        let owned_skill = previous.is_some_and(|p| p.skill.is_some());
        if let Some(old) = previous {
            ensure(
                old.client == id
                    && old.command == command
                    && old.config == config
                    && matches!(old.route.as_str(), "prefer" | "adaptive")
                    && old.skill
                        == if old.route == "prefer" {
                            path.clone()
                        } else {
                            None
                        },
                "profile_changed",
            )?;
            base = settings::edit(base.as_deref(), old, false)?;
        }
        if let Some(ref skill) = path {
            if owned_skill || route == Some("prefer") {
                let prior = read(skill)?;
                if owned_skill {
                    ensure(prior.as_deref() == Some(SKILL.as_bytes()), "skill_changed")?;
                } else {
                    ensure(prior.is_none(), "skill_conflict")?;
                }
                let after = if route == Some("prefer") {
                    Some(SKILL.as_bytes().to_vec())
                } else {
                    None
                };
                changes.push(Edit {
                    path: skill.clone(),
                    before: prior,
                    after,
                });
            }
        }
        let mut record = None;
        if let Some(route) = route {
            ensure(matches!(route, "prefer" | "adaptive"), "invalid_route")?;
            let spec = Record {
                client: id.into(),
                command,
                config: config.clone(),
                skill: if route == "prefer" { path } else { None },
                route: route.into(),
                had_group: settings::had_group(base.as_deref(), id == "codex")?,
                created: base.is_none(),
            };
            base = settings::edit(base.as_deref(), &spec, true)?;
            record = Some(spec);
        }
        changes.push(Edit {
            path: config,
            before,
            after: base,
        });
        Ok((changes, record))
    }
    fn status(&self) -> Result<Value> {
        let (_, state) = self.load()?;
        let mut reports = vec![];
        let installed = self.installed().is_dir()
            && !state.bundle.is_empty()
            && fingerprint(&self.installed()).is_ok_and(|d| d == state.bundle);
        for id in CLIENTS {
            let detected = self.detected(id);
            let owned = state.links.get(id);
            let status = if owned.is_some() {
                match self.plan(id, owned, None) {
                    Err(error) => error.0,
                    Ok(_) if !installed => "missing_bundle",
                    Ok(_) => "managed",
                }
            } else if !detected {
                "not_detected"
            } else {
                match self.plan(id, None, Some("prefer")) {
                    Ok(_) => "available",
                    Err(error) => error.0,
                }
            };
            let adaptive_only = detected
                && owned.is_none()
                && status != "available"
                && self.plan(id, None, Some("adaptive")).is_ok();
            reports.push(
                json!({"id":id,"status":status,"detected":detected,"owned":owned.is_some(),
                "adaptiveOnly":adaptive_only,"route":owned.map(|v|&v.route)}),
            );
        }
        Ok(json!({"ok":true, "installed":installed, "clients":reports}))
    }
    fn update(
        &self,
        source: &Path,
        action: &str,
        route: &str,
        requested: &[String],
    ) -> Result<Value> {
        let lock = fs::File::open(&self.home)?;
        lock.try_lock().map_err(|_| Error("installer_busy"))?;
        let (original, mut state) = self.load()?;
        let destination = self.installed();
        safe(&destination)?;
        let install = action == "install";
        let uninstall = action == "uninstall";
        ensure(
            install || uninstall || action == "disconnect",
            "invalid_action",
        )?;
        let selected: Vec<String> = if uninstall {
            state.links.keys().cloned().collect()
        } else {
            requested.to_vec()
        };
        ensure(
            selected.len() <= 4
                && selected
                    .iter()
                    .enumerate()
                    .all(|(i, s)| CLIENTS.contains(&s.as_str()) && !selected[..i].contains(s)),
            "invalid_clients",
        )?;
        if !install {
            ensure(original.is_some(), "not_installed")?;
        }
        let mut edits = vec![];
        for id in &selected {
            let old = state.links.get(id);
            if install {
                ensure(self.detected(id) || old.is_some(), "not_detected")?;
            }
            if !install && old.is_none() {
                continue;
            }
            let (changes, new) = self.plan(id, old, install.then_some(route))?;
            edits.extend(changes);
            if let Some(record) = new {
                state.links.insert(id.clone(), record);
            } else {
                state.links.remove(id);
            }
        }
        let exists = destination.exists();
        if (uninstall || install) && exists {
            ensure(
                !state.bundle.is_empty() && fingerprint(&destination)? == state.bundle,
                "app_conflict",
            )?;
        }
        if install {
            let digest = fingerprint(source)?;
            ensure(!exists || digest == state.bundle, "different_version")?;
            state.bundle = digest;
            if self.global {
                probe(source)?;
            }
        }
        let receipt = if uninstall {
            None
        } else {
            Some(serde_json::to_vec(&state).map_err(|_| Error("bad_receipt"))?)
        };
        edits.push(Edit {
            path: self.receipt(),
            before: original,
            after: receipt,
        });
        let parent = destination.parent().unwrap();
        let staged = parent.join(format!(".spacedive-{}.app", std::process::id()));
        let copy = install && !exists;
        let remove = uninstall && exists;
        if copy || remove {
            mkdir(parent)?;
            ensure(!staged.try_exists()?, "staging_conflict")?;
        }
        if copy {
            let status = Command::new("/usr/bin/ditto")
                .arg(source)
                .arg(&staged)
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status()?;
            let valid = status.success() && fingerprint(&staged).is_ok_and(|v| v == state.bundle);
            if !valid {
                return Err(Error("copy_failure"));
            }
            ensure(!destination.try_exists()?, "app_conflict")?;
            fs::rename(&staged, &destination)?;
        }
        if remove {
            fs::rename(&destination, &staged)?;
        }
        if let Err(err) = commit(&edits) {
            if remove && !destination.try_exists()? {
                fs::rename(&staged, &destination)?;
            }
            if copy && fingerprint(&destination)? == state.bundle {
                fs::remove_dir_all(&destination)?;
            }
            return Err(err);
        }
        if remove {
            ensure(fingerprint(&staged)? == state.bundle, "app_changed")?;
            fs::remove_dir_all(&staged)?;
        }
        for edit in &edits {
            if edit.after.is_none() && edit.path.ends_with("spacedive-desktop/SKILL.md") {
                let _ = fs::remove_dir(edit.path.parent().unwrap());
            }
        }
        Ok(json!({"ok":true,"action":action,"clients":selected}))
    }
}

// Check only our own signed bundle's core. No configured host commands are run.
fn probe(app: &Path) -> Result<()> {
    let exe = core(app);
    safe(&exe)?;
    let requests = [
        json!({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18",
            "capabilities":{},"clientInfo":{"name":"spacedive-installer","version":env!("CARGO_PKG_VERSION")}}}),
        json!({"jsonrpc":"2.0","method":"notifications/initialized"}),
        json!({"jsonrpc":"2.0","id":2,"method":"tools/list"}),
    ];
    for client in CLIENTS {
        let mut proc = Command::new(&exe)
            .args(["--mcp", "--client", client])
            .env_clear()
            .env("SPACEDIVE_ROUTE", "prefer")
            .current_dir(app)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()?;
        let mut input = proc.stdin.take().unwrap();
        let mut output = proc.stdout.take().unwrap();
        let reader = thread::spawn(move || {
            let mut bytes = Vec::new();
            (&mut output)
                .take(512 * 1024)
                .read_to_end(&mut bytes)
                .map(|_| bytes)
        });
        for request in &requests {
            writeln!(input, "{request}")?;
        }
        drop(input);
        let deadline = Instant::now() + Duration::from_secs(5);
        loop {
            if let Some(status) = proc.try_wait()? {
                ensure(status.success(), "core_not_ready")?;
                break;
            }
            if Instant::now() > deadline {
                let _ = proc.kill();
                let _ = proc.wait();
                return Err(Error("core_timeout"));
            }
            thread::sleep(Duration::from_millis(10));
        }
        let bytes = reader.join().map_err(|_| Error("core_not_ready"))??;
        let messages: Vec<Value> = serde_json::Deserializer::from_slice(&bytes)
            .into_iter()
            .collect::<std::result::Result<_, _>>()
            .map_err(|_| Error("bad_handshake"))?;
        let tools = messages
            .iter()
            .find(|msg| msg["id"] == 2)
            .and_then(|m| m["result"]["tools"].as_array())
            .ok_or(Error("bad_handshake"))?;
        ensure(
            messages
                .iter()
                .any(|m| m["id"] == 1 && m["result"]["serverInfo"]["name"] == "spacedive")
                && ["capabilities", "inspect", "write_text"]
                    .iter()
                    .all(|name| tools.iter().any(|t| t["name"] == *name)),
            "bad_handshake",
        )?;
    }
    Ok(())
}

fn run() -> Result<Value> {
    let exe = env::current_exe()?;
    let app = exe.ancestors().nth(3).ok_or(Error("not_bundled"))?;
    ensure(
        app.file_name().is_some_and(|name| name == APP),
        "not_bundled",
    )?;
    let args: Vec<_> = env::args().skip(1).collect();
    if args == ["--probe"] {
        probe(app)?;
        return Ok(json!({"ok":true,"clients":CLIENTS}));
    }
    let paths = |key| {
        env::var_os(key)
            .filter(|s| !s.is_empty())
            .map(PathBuf::from)
    };
    let profile = Profile::new(
        paths("HOME").ok_or(Error("invalid_home"))?,
        paths("CODEX_HOME"),
        paths("CLAUDE_CONFIG_DIR"),
        true,
    )?;
    match args.as_slice() {
        [flag] if flag == "--status" => profile.status(),
        [flag] if flag == "--check" => {
            let status = profile.status()?;
            if status["installed"] == true {
                let installed = profile.installed();
                // Never execute an unrelated preexisting installation.
                ensure(
                    fingerprint(app)? == fingerprint(&installed)?,
                    "different_version",
                )?;
                probe(&installed)?;
            } else {
                probe(app)?;
            }
            Ok(status)
        }
        [flag, action, route, clients @ ..] if flag == "--apply" => {
            profile.update(app, action, route, clients)
        }
        _ => Err(Error("invalid_action")),
    }
}

fn main() {
    match run() {
        Ok(output) => println!("{output}"),
        Err(error) => {
            println!("{}", json!({"ok":false,"reason":error.0}));
            std::process::exit(1);
        }
    }
}

#[cfg(test)]
mod tests;
