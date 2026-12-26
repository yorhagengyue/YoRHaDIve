//! Cross-session admission, one queue per runtime. The worker also checks
//! the original process-scoped OS lock (covers legacy hosts and the voice
//! app). A ticket is never a permission to execute.
use serde_json::Value;
use std::{
    collections::VecDeque,
    sync::{
        atomic::{AtomicU64, Ordering},
        Mutex,
    },
};
static ORDER: Mutex<VecDeque<u64>> = Mutex::new(VecDeque::new());
static NEXT: AtomicU64 = AtomicU64::new(1);

pub struct Ticket(u64);
impl Ticket {
    pub fn reserve(tool: &str, args: &Value) -> Result<Option<Self>, &'static str> {
        if !(tool == "do" || (matches!(tool, "execute" | "write_text") && args["mode"] == "apply"))
        {
            return Ok(None);
        }
        let mut queue = ORDER.lock().map_err(|_| "scheduler_unavailable")?;
        if queue.len() >= 24 {
            return Err("queue_full");
        }
        if !queue.is_empty() && tool == "do" {
            // Only a batch beginning with a fresh, explicit target can
            // safely wait. A continuation may refer to an old UI listing.
            let first = args["commands"].as_str().unwrap_or("").trim_start();
            if args.get("yes").is_some() || !first.starts_with("switch \"") || first.contains('#') {
                return Err("desktop_busy_refresh_before_acting");
            }
        }
        let n = NEXT.fetch_add(1, Ordering::Relaxed);
        queue.push_back(n);
        Ok(Some(Self(n)))
    }
    pub fn admitted(&self) -> bool {
        ORDER.lock().is_ok_and(|q| q.front() == Some(&self.0))
    }
}
impl Drop for Ticket {
    fn drop(&mut self) {
        if let Ok(mut q) = ORDER.lock() {
            q.retain(|x| *x != self.0)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn serialize_mutations_and_drop_cancelled_queue_entries() {
        let batch = json!({"mode":"apply"});
        let first = Ticket::reserve("execute", &batch).unwrap().unwrap();
        assert!(first.admitted());
        assert!(Ticket::reserve("execute", &json!({"mode":"preview"}))
            .unwrap()
            .is_none());
        assert!(Ticket::reserve("inspect", &json!({})).unwrap().is_none());
        assert!(Ticket::reserve("do", &json!({"commands":"click \"Send\""})).is_err());
        let cancelled = Ticket::reserve("execute", &batch).unwrap().unwrap();
        let next = Ticket::reserve("do", &json!({"commands":"switch \"notepad\"\ndone"}))
            .unwrap()
            .unwrap();
        assert!(!next.admitted());
        drop(cancelled);
        assert!(!next.admitted());
        drop(first);
        assert!(next.admitted());
    }
}
