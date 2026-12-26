//! Private, inherited pipes only. No TCP listener, no shell, no ambient interpreter
//! lookup. A worker is owned by the client that caused it to be started.
use serde_json::{json, Value};
use std::{
    io::{self, BufRead, BufReader, BufWriter, Read, Write},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::mpsc::SyncSender,
    thread,
    time::{Duration, Instant},
};

pub enum Event {
    Request(Value),
    #[cfg(windows)]
    Observed(u64, Value),
    Response(u64, Value),
    BadJson,
    Closed,
    WorkerLost(u64),
}
const LIMIT: u64 = 8 * 1024 * 1024;

pub fn listen(input: impl Read + Send + 'static, tx: SyncSender<Event>, worker: Option<u64>) {
    thread::spawn(move || {
        let mut reader = BufReader::new(input);
        let mut line = Vec::new();
        loop {
            line.clear();
            let Ok(size) = reader.by_ref().take(LIMIT + 1).read_until(b'\n', &mut line) else {
                break;
            };
            if size == 0 {
                break;
            }
            if size as u64 > LIMIT {
                if worker.is_none() {
                    let _ = tx.send(Event::BadJson);
                }
                break;
            }
            let event = match (worker, serde_json::from_slice::<Value>(&line)) {
                (Some(epoch), Ok(value)) => Event::Response(epoch, value),
                (None, Ok(value)) => Event::Request(value),
                (Some(_), Err(_)) => break,
                (None, Err(_)) => Event::BadJson,
            };
            if tx.send(event).is_err() {
                return;
            }
        }
        let _ = tx.send(if let Some(epoch) = worker {
            Event::WorkerLost(epoch)
        } else {
            Event::Closed
        });
    });
}

pub fn emit(to: &mut impl Write, value: &Value) -> io::Result<()> {
    serde_json::to_writer(&mut *to, value)?;
    to.write_all(b"\n")?;
    to.flush()
}

pub struct Worker {
    proc: Child,
    pipe: Option<BufWriter<ChildStdin>>,
}

impl Worker {
    pub fn open(
        dev: &Option<(PathBuf, PathBuf)>,
        tx: SyncSender<Event>,
        init: &Value,
        epoch: u64,
        client: &str,
    ) -> io::Result<Self> {
        let base = std::env::current_exe()?
            .parent()
            .ok_or_else(|| io::Error::other("no root"))?
            .to_owned();
        let mut command = if cfg!(target_os = "macos") {
            Command::new(base.join("spacedive-observe"))
        } else if let Some((python, root)) = dev {
            // Only an explicit development command line can choose a backend.
            let mut cmd = Command::new(python);
            cmd.args(["-I","-B","-X","utf8","-c",
              "import sys; sys.path.insert(0,sys.argv[1]); from spacedive.mcp import main; sys.exit(main())"]).arg(root).current_dir(root);
            cmd
        } else {
            let mut cmd = Command::new(base.join("runtime").join("python.exe"));
            cmd.current_dir(&base)
                .args(["-I", "-B", "-X", "utf8", "-m", "spacedive.mcp"]);
            cmd
        };
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let mut proc = command
            .env("SPACEDIVE_RUNTIME_CLIENT", client)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn()?;
        listen(proc.stdout.take().unwrap(), tx, Some(epoch));
        let mut worker = Self {
            pipe: proc.stdin.take().map(BufWriter::new),
            proc,
        };
        if !cfg!(target_os = "macos") {
            worker.send(&json!({"jsonrpc":"2.0","id":0,"method":"initialize","params":init}))?;
        }
        Ok(worker)
    }
    pub fn send(&mut self, msg: &Value) -> io::Result<()> {
        emit(self.pipe.as_mut().unwrap(), msg)
    }
}

impl Drop for Worker {
    fn drop(&mut self) {
        drop(self.pipe.take());
        // EOF tells the worker to stop the current job and release its locks.
        let deadline = Instant::now() + Duration::from_millis(3500);
        loop {
            match self.proc.try_wait() {
                Ok(Some(_)) => return,
                Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(20)),
                _ => break,
            }
        }
        let _ = self.proc.kill();
        let _ = self.proc.wait();
    }
}
