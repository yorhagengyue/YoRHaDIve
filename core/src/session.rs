//! Data retained by *one* client. Never compare the state of two sessions.
use serde_json::{json, Value};
use std::time::{Duration, Instant};

const MAX_TEXT: usize = 128 * 1024;
const MAX_AGE: Duration = Duration::from_secs(45);

#[derive(Default)]
pub struct Session {
    stamp: u64,
    last: Option<Sample>,
}
struct Sample {
    key: String,
    text: String,
    at: Instant,
}

impl Session {
    pub fn invalidate(&mut self) {
        self.last = None;
    }

    // Bound retention even when the host keeps an idle session alive with pings.
    pub fn expire(&mut self) -> Option<Duration> {
        let remaining = MAX_AGE.saturating_sub(self.last.as_ref()?.at.elapsed());
        if remaining.is_zero() {
            self.invalidate();
            None
        } else {
            Some(remaining)
        }
    }

    /// Explicit opt-in. A revision is not a UI element ID and never authorizes an action.
    /// Do not retain images, errors, partial snapshots or notes. Messages added by the
    /// worker (notices, warnings and hints) must be delivered even on an unchanged read.
    pub fn update(&mut self, key: String, since: u64, result: &mut Value) {
        let previous = self.last.take();
        if result["isError"] != false || !result["content"].is_array() {
            return;
        }
        let Some(info) = result
            .get_mut("_meta")
            .and_then(Value::as_object_mut)
            .and_then(|m| m.remove("spacedive/window"))
        else {
            return;
        };
        if info["complete"] != true || info["identity"].as_str().is_none() {
            return;
        }
        let key = format!("{}:{}", info["identity"], key);
        let Some(content) = result["content"].as_array_mut() else {
            return;
        };
        if content.is_empty() || content.iter().any(|v| v["type"] != "text") {
            return;
        }
        let Some(text) = content[0]["text"]
            .as_str()
            .filter(|s| !s.is_empty() && s.len() <= MAX_TEXT)
        else {
            return;
        };
        let new = text.to_owned();
        let base = self.stamp;
        self.stamp = self.stamp.wrapping_add(1).max(1);
        let mut delta = None;
        if let Some(old) = previous
            .filter(|s| s.key == key && since == base && base != 0 && s.at.elapsed() < MAX_AGE)
        {
            if old.text == new {
                delta = Some(format!(
                    "[revision {}; unchanged since {}]",
                    self.stamp, base
                ));
            } else {
                // One lossless contiguous edit; a full snapshot is cheaper when much changed.
                let a: Vec<_> = old.text.split('\n').collect();
                let b: Vec<_> = new.split('\n').collect();
                let top = a.iter().zip(&b).take_while(|(x, y)| x == y).count();
                let tail = a[top..]
                    .iter()
                    .rev()
                    .zip(b[top..].iter().rev())
                    .take_while(|(x, y)| x == y)
                    .count();
                let patch = json!({"revision":self.stamp, "base":base, "from_line_1":top+1, "remove_lines":a.len()-top-tail, "insert_lines":&b[top..b.len()-tail]}).to_string();
                if patch.len() < new.len() {
                    delta = Some(patch);
                }
            }
        }
        content[0]["text"] = Value::String(
            delta.unwrap_or_else(|| format!("[revision {}; full]\n{}", self.stamp, new)),
        );
        result["_meta"]["spacedive/revision"] = self.stamp.into();
        self.last = Some(Sample {
            key,
            text: new,
            at: Instant::now(),
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn response(text: &str, id: &str) -> Value {
        json!({"content":[{"type":"text","text":text},{"type":"text","text":"advisory"}],"isError":false,
          "_meta":{"spacedive/window":{"complete":true,"identity":id}}})
    }
    #[test]
    fn revisions_are_scoped_and_explicit() {
        let mut s = Session::default();
        for (base, key, hwnd, expected) in [
            (0, "a", "1", "full"),
            (1, "a", "1", "unchanged"),
            (2, "a", "2", "full"),
            (3, "b", "2", "full"),
            (2, "b", "2", "full"),
        ] {
            let mut r = response("hello", hwnd);
            s.update(key.into(), base, &mut r);
            assert!(r["content"][0]["text"].as_str().unwrap().contains(expected));
            assert_eq!(r["content"][1]["text"], "advisory");
            assert!(r["_meta"].get("spacedive/window").is_none());
        }
        s.invalidate();
        let mut r = response("hello", "2");
        s.update("b".into(), 5, &mut r);
        assert!(r["content"][0]["text"].as_str().unwrap().contains("full"));
    }

    #[test]
    fn a_single_line_change_keeps_one_based_coordinates_and_trailing_newlines() {
        let mut s = Session::default();
        let prefix = "x".repeat(400);
        s.update(
            "a".into(),
            0,
            &mut response(&format!("{prefix}\nold\nend\n"), "a"),
        );
        let mut changed = response(&format!("{prefix}\nnew\nline\nend\n"), "a");
        s.update("a".into(), 1, &mut changed);
        let patch: Value =
            serde_json::from_str(changed["content"][0]["text"].as_str().unwrap()).unwrap();
        assert_eq!(patch["from_line_1"], 2);
        assert_eq!(patch["remove_lines"], 1);
        assert_eq!(patch["insert_lines"], json!(["new", "line"]));
    }
    #[test]
    fn idle_text_expires() {
        let mut s = Session::default();
        s.update("x".into(), 0, &mut response("old", "1"));
        assert!(s.expire().is_some());
        s.last.as_mut().unwrap().at -= MAX_AGE;
        assert!(s.expire().is_none());
        assert!(s.last.is_none());
    }
    #[test]
    fn no_partial_stale_or_cross_client_data() {
        let mut a = Session::default();
        let mut b = Session::default();
        a.update("x".into(), 0, &mut response("secret", "1"));
        let mut result = response("public", "1");
        b.update("x".into(), 1, &mut result);
        assert!(!result.to_string().contains("secret"));
        let mut partial = response("partial", "1");
        partial["_meta"]["spacedive/window"]["complete"] = false.into();
        a.update("x".into(), 1, &mut partial);
        assert!(a.last.is_none());
        assert_eq!(partial["content"][0]["text"], "partial");
    }
}
