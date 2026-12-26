//! One-shot JSON client for scripting. Use MCP or the SDK for session state.
//! Invokes the packaged runtime by absolute path, never shell-parses input.
use crate::VERSION;
use serde_json::{json, Value};
use std::{
    env,
    io::{self, BufRead, BufReader, Read, Write},
    process::{Command, Stdio},
};

pub fn help() {
    println!(
        "spacedive-core {VERSION}
  --mcp [--client codex|claude|claude-desktop|cursor|sdk|other]
  --list                     print the tool catalog
  --call TOOL                read one arguments object from stdin and print its JSON result
  --version
Use MCP or the SDK to keep a session. Tool errors exit with 1. Do not replay an uncertain action."
    );
}

fn exchange(
    input: &mut impl Write,
    output: &mut impl BufRead,
    seq: u64,
    method: &str,
    params: Value,
) -> io::Result<Value> {
    let call = json!({"jsonrpc":"2.0","id":seq,"method":method,"params":params});
    writeln!(input, "{call}")?;
    input.flush()?;
    let mut buf = Vec::new();
    output.take(10 * 1024 * 1024).read_until(b'\n', &mut buf)?;
    let response: Value = serde_json::from_slice(&buf)
        .map_err(|_| io::Error::other("Lost connection. Check the target before a retry."))?;
    if response["id"] != seq {
        return Err(io::Error::other("Unexpected response. Do not retry."));
    }
    if let Some(error) = response.get("error") {
        return Err(io::Error::other(
            error["message"]
                .as_str()
                .unwrap_or("Invalid request")
                .to_owned(),
        ));
    }
    Ok(response["result"].clone())
}

pub fn run(name: Option<&str>) -> io::Result<bool> {
    let mut args = json!({});
    if let Some(name) = name {
        let mut data = Vec::new();
        io::stdin()
            .lock()
            .take(8 * 1024 * 1024)
            .read_to_end(&mut data)?;
        if data.len() >= 8 * 1024 * 1024 {
            return Err(io::Error::other("Request too large."));
        }
        if !data.iter().all(u8::is_ascii_whitespace) {
            args = serde_json::from_slice(data.strip_prefix(&[0xef, 0xbb, 0xbf]).unwrap_or(&data))?;
        }
        if !args.is_object() {
            return Err(io::Error::other("Expected a JSON object."));
        }
        if matches!(name, "status" | "cancel")
            || (name == "workflow"
                && (args["background"] == true
                    || args.get("resume").is_some()
                    || args.get("reuse").is_some()
                    || args["remember"] == true))
        {
            return Err(io::Error::other(
                "Session operations require MCP or the SDK.",
            ));
        }
    }
    let mut cmd = Command::new(env::current_exe()?);
    cmd.args(["--mcp", "--client", "sdk"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    let mut proc = cmd.spawn()?;
    let mut input = proc.stdin.take().unwrap();
    let mut output = BufReader::new(proc.stdout.take().unwrap());
    let answer = (|| {
        exchange(
            &mut input,
            &mut output,
            1,
            "initialize",
            json!({"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"spacedive-cli","version":VERSION}}),
        )?;
        writeln!(
            input,
            "{}",
            json!({"jsonrpc":"2.0","method":"notifications/initialized"})
        )?;
        match name {
            None => exchange(&mut input, &mut output, 2, "tools/list", json!({})),
            Some(tool) => exchange(
                &mut input,
                &mut output,
                2,
                "tools/call",
                json!({"name":tool,"arguments":args}),
            ),
        }
    })();
    drop(input);
    drop(output);
    let exit = proc.wait()?;
    let ans = answer?;
    println!("{ans}");
    Ok(exit.success() && ans["isError"] != true)
}
