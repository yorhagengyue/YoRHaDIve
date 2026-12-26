use crate::{ensure, Error, Result};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Read, Write},
    os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt},
    path::{Component, Path, PathBuf},
};

// Check each component in order. Never follow a settings symlink to a
// different profile or replace a hard-linked/shared configuration.
pub fn safe(path: &Path) -> Result<()> {
    ensure(path.is_absolute(), "invalid_path")?;
    let mut current = PathBuf::new();
    for part in path.components() {
        ensure(
            matches!(part, Component::Normal(_) | Component::RootDir),
            "invalid_path",
        )?;
        current.push(part);
        match fs::symlink_metadata(&current) {
            Ok(meta) => {
                ensure(!meta.is_symlink(), "linked_path")?;
                if current != path {
                    ensure(meta.is_dir(), "invalid_path")?;
                }
            }
            Err(e) if e.kind() == io::ErrorKind::NotFound => {}
            Err(_) => return Err(Error("access_denied")),
        }
    }
    Ok(())
}

pub fn read(path: &Path) -> Result<Option<Vec<u8>>> {
    safe(path)?;
    let meta = match fs::symlink_metadata(path) {
        Ok(v) => v,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err(Error("access_denied")),
    };
    ensure(
        meta.is_file() && meta.nlink() == 1 && meta.len() <= 8 * 1024 * 1024,
        "invalid_file",
    )?;
    let mut file = File::open(path)?;
    let opened = file.metadata()?;
    ensure(
        opened.dev() == meta.dev() && opened.ino() == meta.ino(),
        "file_changed",
    )?;
    let mut data = vec![];
    Read::by_ref(&mut file)
        .take(meta.len() + 1)
        .read_to_end(&mut data)?;
    ensure(data.len() as u64 == meta.len(), "file_changed")?;
    Ok(Some(data))
}

pub fn mkdir(path: &Path) -> Result<()> {
    safe(path)?;
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(path)?;
    safe(path)
}

#[derive(Clone)]
pub struct Edit {
    pub path: PathBuf,
    pub before: Option<Vec<u8>>,
    pub after: Option<Vec<u8>>,
}

fn replace(path: &Path, old: Option<&[u8]>, new: Option<&[u8]>) -> Result<()> {
    ensure(read(path)?.as_deref() == old, "file_changed")?;
    if old == new {
        return Ok(());
    }
    let Some(bytes) = new else {
        fs::remove_file(path)?;
        return Ok(());
    };
    let parent = path.parent().ok_or(Error("invalid_path"))?;
    mkdir(parent)?;
    let scratch = parent.join(format!(".spacedive-{}-tmp", std::process::id()));
    let mut file = OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(&scratch)?;
    let result = (|| {
        file.write_all(bytes)?;
        file.sync_all()?;
        drop(file);
        ensure(read(path)?.as_deref() == old, "file_changed")?;
        if old.is_some() {
            fs::rename(&scratch, path)?;
        } else {
            fs::hard_link(&scratch, path)?;
        }
        Ok(())
    })();
    let _ = fs::remove_file(&scratch);
    result
}

pub fn commit(edits: &[Edit]) -> Result<()> {
    for (i, edit) in edits.iter().enumerate() {
        if let Err(err) = replace(&edit.path, edit.before.as_deref(), edit.after.as_deref()) {
            let mut restored = true;
            for prior in edits[..i].iter().rev() {
                if replace(&prior.path, prior.after.as_deref(), prior.before.as_deref()).is_err() {
                    restored = false;
                }
            }
            ensure(restored, "rollback_conflict")?;
            return Err(err);
        }
    }
    Ok(())
}

pub fn fingerprint(root: &Path) -> Result<String> {
    fn collect(dir: &Path, hash: &mut Sha256, depth: usize, count: &mut u32) -> Result<()> {
        ensure(depth < 6, "unexpected_bundle")?;
        let mut items = fs::read_dir(dir)?.collect::<std::io::Result<Vec<_>>>()?;
        items.sort_by_key(|item| item.file_name());
        for item in items {
            *count += 1;
            ensure(*count <= 80, "unexpected_bundle")?;
            let name = item.file_name();
            let label = name.to_str().ok_or(Error("unexpected_bundle"))?;
            let path = item.path();
            let meta = fs::symlink_metadata(&path)?;
            ensure(!meta.is_symlink(), "linked_bundle")?;
            hash.update(label.as_bytes());
            hash.update([0, depth as u8, u8::from(meta.is_dir())]);
            if meta.is_dir() {
                collect(&path, hash, depth + 1, count)?;
            } else {
                ensure(
                    meta.is_file() && meta.nlink() == 1 && meta.len() <= 64 * 1024 * 1024,
                    "unexpected_bundle",
                )?;
                hash.update(meta.len().to_be_bytes());
                hash.update(fs::read(path)?);
            }
        }
        Ok(())
    }
    safe(root)?;
    let mut hash = Sha256::new();
    collect(root, &mut hash, 0, &mut 0)?;
    Ok(format!("{:x}", hash.finalize()))
}
