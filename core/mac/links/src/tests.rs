use super::*;
use std::os::unix::fs::symlink;
use std::sync::atomic::{AtomicU64, Ordering};

struct Fixture {
    root: PathBuf,
    source: PathBuf,
    user: Profile,
    all: Vec<String>,
}

fn put(path: impl AsRef<Path>, data: impl AsRef<[u8]>) {
    let path = path.as_ref();
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(path, data).unwrap();
}

impl Fixture {
    fn new() -> Self {
        static N: AtomicU64 = AtomicU64::new(0);
        let scratch = std::env::current_dir()
            .unwrap()
            .canonicalize()
            .unwrap()
            .join("target");
        let root = scratch.join(format!(
            "test-{}-{}",
            std::process::id(),
            N.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir_all(&scratch).unwrap();
        fs::create_dir(&root).unwrap();
        let home = root.join("test home 测试");
        let source = root.join(APP);
        put(core(&source), b"synthetic test core");
        for dir in [
            ".cursor",
            ".codex",
            ".claude",
            "Library/Application Support/Claude",
        ] {
            fs::create_dir_all(home.join(dir)).unwrap();
        }
        let user = Profile::new(home, None, None, false).unwrap();
        Self {
            root,
            source,
            user,
            all: CLIENTS.iter().map(|s| s.to_string()).collect(),
        }
    }
    fn apply(&self, action: &str) -> Result<Value> {
        self.user.update(&self.source, action, "prefer", &self.all)
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

#[test]
fn four_clients_lifecycle_and_exact_round_trip() {
    let f = Fixture::new();
    let codex = "\u{feff}model = 'test'\r\n# custom\r\n[mcp_servers.other]\r\ncommand = 'x'\r\n";
    let claude = r#"  {"projects":{"a":{"p":"\u6d4b"}},"number":1.2700,"mcpServers" : { "sample" : {"x":true} }} "#;
    let cursor = "{\n  \"mcpServers\": {  }\n}";
    let desk = r#"{"preferences":{"theme":"system"}}"#;
    let inputs = [codex, claude, desk, cursor];
    for (id, original) in CLIENTS.iter().zip(inputs) {
        put(f.user.config(id).unwrap(), original);
    }
    f.apply("install").unwrap();
    let records = f.user.load().unwrap().1.links;
    assert_eq!(records.len(), 4);
    assert!(f.user.status().unwrap()["clients"]
        .as_array()
        .unwrap()
        .iter()
        .all(|c| c["status"] == "managed"));
    for id in CLIENTS {
        let path = f.user.config(id).unwrap();
        let contents = fs::read_to_string(path).unwrap();
        assert!(
            contents.contains("--client")
                && contents.contains(id)
                && contents.contains("SPACEDIVE_ROUTE")
        );
        assert!(!contents.contains("--dev-worker"));
        if let Some(skill) = f.user.skill(id) {
            assert_eq!(fs::read_to_string(skill).unwrap(), SKILL);
        }
    }
    f.apply("install").unwrap();
    f.apply("disconnect").unwrap();
    for (id, original) in CLIENTS.iter().zip(inputs) {
        assert_eq!(
            fs::read(f.user.config(id).unwrap()).unwrap(),
            original.as_bytes()
        );
    }
    assert!(f.user.installed().is_dir());
    f.apply("uninstall").unwrap();
    assert!(!f.user.installed().exists() && !f.user.receipt().exists());
}

#[test]
fn refusal_never_overwrites_existing_client_or_skill() {
    let f = Fixture::new();
    let codex = f.user.config("codex").unwrap();
    for s in [
        "[mcp_servers.spacedive]\ncommand='other'\n",
        "bad : toml",
        "mcp_servers = false",
    ] {
        put(&codex, s);
        assert!(f.apply("install").is_err());
        assert_eq!(fs::read_to_string(&codex).unwrap(), s);
        assert!(!f.user.installed().exists());
    }
    fs::remove_file(&codex).unwrap();
    let path = f.user.config("cursor").unwrap();
    for s in [
        r#"{"mcpServers":{"spacedive":null}}"#,
        r#"{"mcpServers":null}"#,
        r#"{"a":1,"\u0061":2}"#,
        r#"{"u":[{"repeat":1,"repeat":2}]}"#,
        r#"{"projects":{"a":{"mcpServers":{"spacedive":{}}}}}"#,
        "not JSON",
    ] {
        put(&path, s);
        assert!(f.apply("install").is_err());
        assert_eq!(fs::read_to_string(&path).unwrap(), s);
        assert!(!codex.exists());
    }
    fs::remove_file(path).unwrap();
    let skill = f.user.skill("codex").unwrap();
    put(&skill, "owned by someone else");
    assert!(f.apply("install").is_err());
    let reports = f.user.status().unwrap();
    assert_eq!(reports["clients"][0]["adaptiveOnly"], true);
    f.user
        .update(&f.source, "install", "adaptive", &["codex".into()])
        .unwrap();
    f.apply("uninstall").unwrap();
    assert_eq!(fs::read_to_string(skill).unwrap(), "owned by someone else");
}

#[test]
fn edited_entry_or_bundle_is_never_removed() {
    let f = Fixture::new();
    f.apply("install").unwrap();
    let path = f.user.config("claude").unwrap();
    let original = fs::read_to_string(&path).unwrap();
    let adjusted = original.replace("prefer", "adaptive");
    put(&path, &adjusted);
    assert!(f.apply("uninstall").is_err());
    assert_eq!(fs::read_to_string(&path).unwrap(), adjusted);
    put(path, original);
    put(
        f.user.installed().join("Contents/user.txt"),
        "unmanaged file",
    );
    assert!(f.apply("uninstall").is_err());
    assert!(f.user.receipt().exists() && f.user.installed().exists());
}

#[test]
fn user_additions_survive_disconnect_and_mode_changes() {
    let f = Fixture::new();
    f.apply("install").unwrap();
    let path = f.user.config("cursor").unwrap();
    let mut data: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
    data["mcpServers"]["other"] = json!({"command":"unrelated"});
    data["new"] = json!(42);
    put(&path, serde_json::to_vec_pretty(&data).unwrap());
    f.user
        .update(&f.source, "install", "adaptive", &["cursor".into()])
        .unwrap();
    assert!(!f.user.skill("cursor").unwrap().exists());
    f.user
        .update(&f.source, "disconnect", "prefer", &["cursor".into()])
        .unwrap();
    let remaining: Value = serde_json::from_slice(&fs::read(path).unwrap()).unwrap();
    assert_eq!(
        remaining,
        json!({"mcpServers":{"other":{"command":"unrelated"}},"new":42})
    );
    assert!(f.user.config("claude").unwrap().is_file());
    f.apply("uninstall").unwrap();
    assert!(!f.user.config("claude").unwrap().exists());
}

#[test]
fn shared_configs_rejected_and_rollback_does_not_clobber_a_concurrent_edit() {
    let f = Fixture::new();
    let path = f.user.config("claude").unwrap();
    let target = f.root.join("target");
    put(&target, b"{}");
    symlink(&target, &path).unwrap();
    assert!(f.apply("install").is_err());
    fs::remove_file(&path).unwrap();
    fs::hard_link(&target, &path).unwrap();
    assert!(f.apply("install").is_err());
    let a = f.root.join("a");
    let b = f.root.join("b");
    put(&b, b"user");
    let change = |p: &Path| Edit {
        path: p.to_owned(),
        before: None,
        after: Some(b"changed".to_vec()),
    };
    assert!(commit(&[change(&a), change(&b)]).is_err());
    assert!(!a.exists());
    assert_eq!(fs::read(b).unwrap(), b"user");
}

#[test]
fn custom_profiles_and_detection() {
    let mut f = Fixture::new();
    let profile = f.user.home.join(".test-profile");
    f.user = Profile::new(
        f.user.home.clone(),
        Some(profile.join("codex")),
        Some(profile.clone()),
        false,
    )
    .unwrap();
    assert!(!f.user.detected("codex"));
    assert!(f.apply("install").is_err());
    fs::create_dir_all(&f.user.codex).unwrap();
    f.apply("install").unwrap();
    assert!(profile.join(".claude.json").is_file());
    assert!(profile.join("codex/config.toml").is_file());
    f.apply("uninstall").unwrap();
}
