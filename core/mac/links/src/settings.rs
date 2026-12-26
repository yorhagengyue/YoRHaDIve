use crate::{ensure, Error, Record, Result};
use serde_json::{json, value::RawValue, Value};
use std::collections::BTreeMap;

const BEGIN: &str = "# >>> spacedive managed macOS 3";
const END: &str = "# <<< spacedive managed macOS 3";
const NAME: &str = "spacedive";

#[derive(Debug)]
struct Member {
    start: usize,
    value: usize,
    end: usize,
    after: usize,
}

fn skip(bytes: &[u8], mut i: usize) -> usize {
    while bytes.get(i).is_some_and(u8::is_ascii_whitespace) {
        i += 1;
    }
    i
}

// Keep the user's original bytes. Parsing into Value alone would silently
// collapse duplicate keys, reformat numbers and normalize unrelated strings.
fn members(s: &str, depth: usize) -> Result<BTreeMap<String, Member>> {
    ensure(depth < 96, "invalid_json")?;
    let bytes = s.as_bytes();
    let mut i = skip(bytes, 0);
    ensure(bytes.get(i) == Some(&b'{'), "invalid_json")?;
    i += 1;
    let mut result = BTreeMap::new();
    let mut previous = None;
    loop {
        let name = skip(bytes, i);
        if bytes.get(name) == Some(&b'}') {
            break;
        }
        let mut keys = serde_json::Deserializer::from_str(&s[name..]).into_iter::<String>();
        let key = keys
            .next()
            .ok_or(Error("invalid_json"))?
            .map_err(|_| Error("invalid_json"))?;
        let colon = skip(bytes, name + keys.byte_offset());
        ensure(bytes.get(colon) == Some(&b':'), "invalid_json")?;
        let value = skip(bytes, colon + 1);
        let mut values = serde_json::Deserializer::from_str(&s[value..]).into_iter::<&RawValue>();
        let raw = values
            .next()
            .ok_or(Error("invalid_json"))?
            .map_err(|_| Error("invalid_json"))?;
        unique(raw.get(), depth + 1)?;
        let end = value + values.byte_offset();
        let next = skip(bytes, end);
        let comma = bytes.get(next) == Some(&b',');
        let start = if comma {
            name
        } else {
            previous.unwrap_or(name)
        };
        let after = if comma { next + 1 } else { end };
        ensure(
            result
                .insert(
                    key,
                    Member {
                        start,
                        value,
                        end,
                        after,
                    },
                )
                .is_none(),
            "duplicate_key",
        )?;
        if !comma {
            break;
        }
        previous = Some(next);
        i = after;
    }
    Ok(result)
}

fn unique(s: &str, depth: usize) -> Result<()> {
    ensure(depth < 96, "invalid_json")?;
    match s.trim_start().as_bytes().first() {
        Some(b'{') => {
            members(s, depth)?;
        }
        Some(b'[') => {
            let items: Vec<&RawValue> =
                serde_json::from_str(s).map_err(|_| Error("invalid_json"))?;
            for item in items {
                unique(item.get(), depth + 1)?;
            }
        }
        _ => {}
    }
    Ok(())
}

fn json_doc(s: &str) -> Result<Value> {
    let value: Value = serde_json::from_str(s).map_err(|_| Error("invalid_json"))?;
    members(s, 0)?;
    if let Some(group) = value.get("mcpServers") {
        ensure(group.is_object(), "invalid_mcp_group")?;
    }
    Ok(value)
}

fn json_edit(s: &str, entry: &Value, add: bool, had_group: bool) -> Result<String> {
    let mut expected = json_doc(s)?;
    if let Some(projects) = expected.get("projects").and_then(Value::as_object) {
        ensure(
            !projects
                .values()
                .any(|p| p.get("mcpServers").is_some_and(|m| m.get(NAME).is_some())),
            "project_conflict",
        )?;
    }
    let root = members(s, 0)?;
    let group = root.get("mcpServers");
    let mut out = s.to_string();
    if add {
        ensure(expected["mcpServers"].get(NAME).is_none(), "name_conflict")?;
        let (object, at, field) = match group {
            Some(g) => (
                &expected["mcpServers"],
                g.value,
                format!(r#""spacedive":{entry}"#),
            ),
            None => (
                &expected,
                skip(s.as_bytes(), 0),
                format!(r#""mcpServers":{{"spacedive":{entry}}}"#),
            ),
        };
        let comma = if object.as_object().is_some_and(|o| !o.is_empty()) {
            ","
        } else {
            ""
        };
        out.insert_str(at + 1, &(field + comma));
        expected["mcpServers"][NAME] = entry.clone();
    } else {
        ensure(
            expected["mcpServers"].get(NAME) == Some(entry),
            "managed_entry_changed",
        )?;
        let g = group.ok_or(Error("managed_entry_changed"))?;
        let entries = members(&s[g.value..g.end], 0)?;
        if entries.len() == 1 && !had_group {
            out.replace_range(g.start..g.after, "");
            expected.as_object_mut().unwrap().remove("mcpServers");
        } else {
            let m = entries.get(NAME).ok_or(Error("managed_entry_changed"))?;
            out.replace_range(g.value + m.start..g.value + m.after, "");
            expected["mcpServers"].as_object_mut().unwrap().remove(NAME);
        }
    }
    ensure(json_doc(&out)? == expected, "unsafe_json_edit")?;
    Ok(out)
}

fn toml_doc(s: &str) -> Result<toml::Table> {
    let table: toml::Table = toml::from_str(s).map_err(|_| Error("invalid_toml"))?;
    if let Some(group) = table.get("mcp_servers") {
        ensure(group.is_table(), "invalid_mcp_group")?;
    }
    Ok(table)
}

fn toml_edit(s: &str, entry: &Value, add: bool, had_group: bool) -> Result<String> {
    let mut expected = toml_doc(s)?;
    let raw = format!("\n{BEGIN}\n[mcp_servers.spacedive]\ncommand = {}\nargs = {}\nenv = {{ SPACEDIVE_ROUTE = {} }}\ntool_timeout_sec = 120\n{END}\n",
        entry["command"], entry["args"], entry["env"]["SPACEDIVE_ROUTE"]);
    let managed = toml_doc(&raw)?["mcp_servers"][NAME].clone();
    let group = expected
        .entry("mcp_servers")
        .or_insert_with(|| toml::Value::Table(toml::Table::new()))
        .as_table_mut()
        .ok_or(Error("invalid_mcp_group"))?;
    let block = if s.contains("\r\n") {
        raw.replace('\n', "\r\n")
    } else {
        raw
    };
    let out = if add {
        ensure(
            !s.contains(BEGIN) && !s.contains(END) && !group.contains_key(NAME),
            "name_conflict",
        )?;
        group.insert(NAME.into(), managed);
        format!("{s}{block}")
    } else {
        ensure(
            group.get(NAME) == Some(&managed) && s.matches(&block).count() == 1,
            "managed_entry_changed",
        )?;
        group.remove(NAME);
        if group.is_empty() && !had_group {
            expected.remove("mcp_servers");
        }
        s.replacen(&block, "", 1)
    };
    ensure(toml_doc(&out)? == expected, "unsafe_toml_edit")?;
    Ok(out)
}

fn source(before: Option<&[u8]>, toml: bool) -> Result<(&str, bool)> {
    let raw = match before {
        None => {
            if toml {
                ""
            } else {
                "{}"
            }
        }
        Some(v) => std::str::from_utf8(v).map_err(|_| Error("invalid_encoding"))?,
    };
    let s = raw.strip_prefix('\u{feff}').unwrap_or(raw);
    Ok((s, s.len() != raw.len()))
}

pub fn had_group(before: Option<&[u8]>, codex: bool) -> Result<bool> {
    let (s, _) = source(before, codex)?;
    if codex {
        Ok(toml_doc(s)?.contains_key("mcp_servers"))
    } else {
        Ok(json_doc(s)?.get("mcpServers").is_some())
    }
}

pub fn edit(before: Option<&[u8]>, spec: &Record, add: bool) -> Result<Option<Vec<u8>>> {
    let codex = spec.client == "codex";
    let (s, bom) = source(before, codex)?;
    let mut entry = json!({"command":spec.command,
        "args":["--mcp","--client",spec.client],"env":{"SPACEDIVE_ROUTE":spec.route}});
    if spec.client == "claude" {
        entry["type"] = json!("stdio");
    }
    let mut edited = if codex {
        toml_edit(s, &entry, add, spec.had_group)?
    } else {
        json_edit(s, &entry, add, spec.had_group)?
    };
    if !add && spec.created && edited == if codex { "" } else { "{}" } {
        return Ok(None);
    }
    if bom {
        edited.insert(0, '\u{feff}');
    }
    Ok(Some(edited.into_bytes()))
}
