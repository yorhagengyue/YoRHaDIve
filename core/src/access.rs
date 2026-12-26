//! Per-install and per-client limits. The launcher supplies the client slot.
//! Host names in initialize are only display labels, never authority.
use serde::Deserialize;
use serde_json::Value;
use std::{collections::BTreeMap, fs, path::PathBuf};

const MAX: u64 = 65536;
pub const CLIENTS: [&str; 6] = [
    "codex",
    "claude",
    "claude-desktop",
    "cursor",
    "sdk",
    "other",
];

pub fn home() -> Option<PathBuf> {
    if cfg!(target_os = "macos") {
        std::env::var_os("HOME")
            .map(|s| PathBuf::from(s).join("Library/Application Support/spacedive"))
    } else {
        std::env::var_os("LOCALAPPDATA").map(|s| PathBuf::from(s).join("spacedive"))
    }
    .filter(|p| p.is_absolute())
}

#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Policy {
    disabled: bool,
    read_only: bool,
    deny_tools: Vec<String>,
    closed: Vec<String>,
    clients: BTreeMap<String, Limits>,
}

#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Limits {
    disabled: bool,
    read_only: bool,
    deny_tools: Vec<String>,
    closed: Vec<String>,
}

fn read(p: &std::path::Path) -> Result<Option<String>, ()> {
    match fs::metadata(p) {
        Ok(m) if m.is_file() && m.len() <= MAX => fs::read_to_string(p).map(Some).map_err(|_| ()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        _ => Err(()),
    }
}
fn parse(s: &str) -> Result<Policy, ()> {
    let p: Policy = serde_json::from_str(s.trim_start_matches('\u{feff}')).map_err(|_| ())?;
    if p.clients.keys().any(|v| !CLIENTS.contains(&v.as_str()))
        || p.closed
            .iter()
            .chain(&p.deny_tools)
            .chain(
                p.clients
                    .values()
                    .flat_map(|v| v.closed.iter().chain(&v.deny_tools)),
            )
            .any(|v| v.trim().is_empty())
    {
        return Err(());
    }
    Ok(p)
}

fn normalized(s: &str) -> String {
    s.trim()
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or("")
        .to_lowercase()
        .trim_end_matches(".exe")
        .to_owned()
}

fn blocks(policy: &Policy, slot: &str, tool: &str, args: &Value, mac: bool) -> bool {
    let fallback = Limits::default();
    let local = policy.clients.get(slot).unwrap_or(&fallback);
    let writes = matches!(tool, "do" | "note")
        || (matches!(tool, "write_text" | "execute") && args["mode"] != "preview");
    if policy.disabled
        || local.disabled
        || (writes && (policy.read_only || local.read_only))
        || policy
            .deny_tools
            .iter()
            .chain(&local.deny_tools)
            .any(|s| s.trim().eq_ignore_ascii_case(tool))
    {
        return true;
    }
    let app = if matches!(tool, "execute" | "excel_preview" | "excel_info") {
        "excel"
    } else {
        args["app"].as_str().unwrap_or("")
    };
    let name = normalized(app);
    // An untargeted/alias lookup, free-form UI batch or screenshot cannot
    // prove that it only touched a permitted app. Require an exact tool.
    let restrict = |value: &str| {
        if matches!(tool, "do" | "look" | "note" | "manual") {
            return true;
        }
        let target = normalized(value);
        if mac && matches!(tool, "write_text" | "inspect" | "observe") {
            // Localized display names can be aliases. While there is a
            // deny list, require bundle identifiers in both the request
            // and the policy. Ambiguous aliases fail closed.
            return !name.contains('.') || !target.contains('.') || target == name;
        }
        target == name
    };
    policy
        .closed
        .iter()
        .chain(&local.closed)
        .any(|s| restrict(s))
}
pub fn allow(slot: &str, tool: &str, args: &Value) -> bool {
    if matches!(tool, "capabilities" | "status" | "cancel") {
        return true;
    }
    let Some(dir) = home() else { return false };
    let p = match read(&dir.join("access.json")) {
        Ok(None) => Policy::default(),
        Ok(Some(data)) => match parse(&data) {
            Ok(p) => p,
            Err(_) => return false,
        },
        Err(_) => return false,
    };
    if blocks(&p, slot, tool, args, cfg!(target_os = "macos")) {
        return false;
    }
    if tool == "observe" || cfg!(target_os = "macos") {
        match read(&dir.join("agents.json")) {
            Ok(None) => {}
            Ok(Some(data)) => {
                let Ok(rules) = serde_json::from_str::<Value>(data.trim_start_matches('\u{feff}'))
                else {
                    return false;
                };
                let Some(obj) = rules.as_object() else {
                    return false;
                };
                if obj
                    .keys()
                    .any(|k| !matches!(k.as_str(), "closed" | "logbook"))
                {
                    return false;
                }
                if let Some(on) = obj.get("logbook") {
                    if !on.is_boolean()
                        && !matches!(
                            on.as_str().map(str::to_lowercase).as_deref(),
                            Some("true" | "yes" | "on" | "false" | "no" | "off")
                        )
                    {
                        return false;
                    }
                }
                let list = match obj.get("closed") {
                    Some(Value::String(v)) => vec![v.clone()],
                    None => Vec::new(),
                    Some(Value::Array(v)) => match v
                        .iter()
                        .map(|s| s.as_str().map(String::from))
                        .collect::<Option<Vec<_>>>()
                    {
                        Some(names) => names,
                        None => return false,
                    },
                    _ => return false,
                };
                if list.iter().any(|s| s.trim().is_empty())
                    || blocks(
                        &Policy {
                            closed: list,
                            ..Default::default()
                        },
                        slot,
                        tool,
                        args,
                        cfg!(target_os = "macos"),
                    )
                {
                    return false;
                }
            }
            Err(_) => return false,
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn restricted_scope() {
        let p=parse(r#"{"clients":{"codex":{"closed":["Word.EXE"],"read_only":true}},"deny_tools":["note"]}"#).unwrap();
        assert!(blocks(
            &p,
            "codex",
            "inspect",
            &json!({"app":"Word"}),
            false
        ));
        assert!(!blocks(
            &p,
            "claude",
            "inspect",
            &json!({"app":"Word"}),
            false
        ));
        assert!(blocks(&p, "claude", "note", &Value::Null, false));
        assert!(blocks(
            &p,
            "codex",
            "execute",
            &json!({"mode":"apply"}),
            false
        ));
        assert!(!blocks(
            &p,
            "codex",
            "execute",
            &json!({"mode":"preview"}),
            false
        ));
        assert!(blocks(&p, "codex", "look", &json!({"app":"mail"}), false));
    }
    #[test]
    fn scope_gates_native_discovery_and_aliases() {
        let p = parse(r#"{"closed":["excel.exe"],"clients":{"codex":{"closed":["WinWord"]}}}"#)
            .unwrap();
        for tool in [
            "excel_info",
            "excel_preview",
            "execute",
            "do",
            "look",
            "note",
            "manual",
        ] {
            assert!(blocks(&p, "sdk", tool, &Value::Null, false));
        }
        let m = parse(r#"{"closed":["com.apple.textedit"]}"#).unwrap();
        assert!(blocks(
            &m,
            "sdk",
            "inspect",
            &json!({"app":"TextEdit"}),
            true
        ));
        assert!(blocks(
            &m,
            "sdk",
            "inspect",
            &json!({"app":"com.apple.TextEdit"}),
            true
        ));
        assert!(!blocks(
            &m,
            "sdk",
            "inspect",
            &json!({"app":"com.apple.finder"}),
            true
        ));
    }
    #[test]
    fn unknown_is_closed() {
        for bad in [
            r#"{"client":{}}"#,
            r#"{"disabled":"true"}"#,
            r#"{"clients":{"codex":{"deny":[]}}}"#,
            r#"{"clients":{"something":{}}}"#,
        ] {
            assert!(parse(bad).is_err())
        }
    }
}
