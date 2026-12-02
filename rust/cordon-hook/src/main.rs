// Engineered by uncoalesced
//! `cordon-hook`: the native `cordon hook` for agents that can only run a command per event
//! (Codex, Gemini CLI, Cursor, Hermes). Python pays ~300 ms of interpreter start per tool call;
//! this posts the payload to the per-user daemon (cordon/wrapper/daemon.py) over loopback instead.
//!
//! - SessionStart goes to `python -m cordon.wrapper.cli serve --ensure`: it starts the daemon and
//!   finds the agent pid by walking ancestors, which only Python (psutil) knows how to score.
//! - Every other event is one HTTP/1.0 POST, the same exchange as daemon._request.
//! - Daemon unreachable or not 2xx: run the Python hook with the same stdin, as before.
//!
//! It always exits 0 and never writes stdout: agents add hook stdout to the model's context.

use std::env;
use std::io::{self, ErrorKind, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::process::{Command, Stdio};
use std::time::Duration;

const DEFAULT_PORT: u16 = 47821;
const PROTOCOL: &str = "1";
// A refused loopback connect can take ~2 s on Windows (SYN retries); the daemon answers in < 1 ms.
const CONNECT_TIMEOUT: Duration = Duration::from_millis(250);
const IO_TIMEOUT: Duration = Duration::from_secs(2);
// Must equal hook._START_EVENTS (tests/test_rust_hook.py checks).
const START_EVENTS: [&str; 3] = ["SessionStart", "on_session_start", "sessionStart"];

#[derive(Debug, Default, PartialEq)]
struct Args {
    run_root: Option<String>,
    python: Option<String>,
}

fn parse_args<I: IntoIterator<Item = String>>(argv: I) -> Args {
    let mut args = Args::default();
    let mut it = argv.into_iter();
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--run-root" => args.run_root = it.next(),
            "--python" => args.python = it.next(),
            _ => {} // unknown words are ignored: a hook must never fail the agent's tool call
        }
    }
    args
}

fn strip_bom(raw: &[u8]) -> &[u8] {
    // PowerShell and some Windows shells prepend a UTF-8 BOM when piping text.
    raw.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(raw)
}

fn is_start(body: &[u8]) -> bool {
    serde_json::from_slice::<serde_json::Value>(body)
        .ok()
        .and_then(|v| {
            v.get("hook_event_name")?
                .as_str()
                .map(|n| START_EVENTS.contains(&n))
        })
        .unwrap_or(false)
}

/// Percent-encode everything but unreserved bytes: parse_qs would read a literal `+` as a space.
fn quote(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for &b in value.as_bytes() {
        if b.is_ascii_alphanumeric() || b"-._~/".contains(&b) {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

fn hook_target(run_root: Option<&str>, agent_pid: Option<u32>) -> String {
    let mut query = Vec::new();
    if let Some(root) = run_root {
        query.push(format!("run_root={}", quote(root)));
    }
    if let Some(pid) = agent_pid {
        query.push(format!("agent_pid={pid}"));
    }
    if query.is_empty() {
        "/hook".to_string()
    } else {
        format!("/hook?{}", query.join("&"))
    }
}

/// POST the payload. Ok(Some(status)) = answered; Ok(None) = sent but no reply in time, so the
/// daemon may already have recorded it; Err = never delivered (refused, reset, not HTTP).
fn post(port: u16, target: &str, body: &[u8]) -> io::Result<Option<u16>> {
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let mut conn = TcpStream::connect_timeout(&addr, CONNECT_TIMEOUT)?;
    conn.set_read_timeout(Some(IO_TIMEOUT))?;
    conn.set_write_timeout(Some(IO_TIMEOUT))?;
    conn.set_nodelay(true)?;
    let head = format!(
        "POST {target} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\n\
         Content-Length: {}\r\nX-Cordon-Protocol: {PROTOCOL}\r\n\r\n",
        body.len()
    );
    let mut request = head.into_bytes();
    request.extend_from_slice(body);
    conn.write_all(&request)?;

    // Only the status line matters; stop reading once it is in.
    let mut reply = Vec::new();
    let mut chunk = [0u8; 512];
    while !reply.windows(2).any(|w| w == b"\r\n") {
        match conn.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => reply.extend_from_slice(&chunk[..n]),
            Err(e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => {
                return Ok(None)
            }
            Err(e) => return Err(e),
        }
    }
    let status = std::str::from_utf8(&reply)
        .ok()
        .and_then(|text| text.split_whitespace().nth(1)?.parse::<u16>().ok());
    status
        .map(Some)
        .ok_or_else(|| io::Error::new(ErrorKind::InvalidData, "not an HTTP reply"))
}

/// True when the event is taken care of; false means record it the old way.
fn delivered(result: io::Result<Option<u16>>) -> bool {
    match result {
        Ok(Some(status)) => (200..300).contains(&status),
        // A second marker from the fallback would double the event; losing one is the lesser harm.
        Ok(None) => true,
        Err(_) => false,
    }
}

fn run_python(python: Option<&str>, subcommand: &[&str], run_root: Option<&str>, body: &[u8]) {
    let Some(python) = python else { return };
    let mut cmd = Command::new(python);
    // -P: `python -m` would otherwise put the agent's cwd first on sys.path.
    cmd.args(["-P", "-m", "cordon.wrapper.cli"])
        .args(subcommand);
    if let Some(root) = run_root {
        cmd.args(["--run-root", root]);
    }
    cmd.stdin(Stdio::piped()).stdout(Stdio::null());
    if let Ok(mut child) = cmd.spawn() {
        if let Some(mut stdin) = child.stdin.take() {
            let _ = stdin.write_all(body);
        } // dropped here: EOF for the child
        let _ = child.wait();
    }
}

fn env_nonempty(name: &str) -> Option<String> {
    env::var(name).ok().filter(|v| !v.is_empty())
}

fn main() {
    let args = parse_args(
        env::args_os()
            .skip(1)
            .map(|a| a.to_string_lossy().into_owned()),
    );
    if env::var_os("CORDON_DISABLE").is_some_and(|v| !v.is_empty()) {
        return;
    }
    let mut raw = Vec::new();
    if io::stdin().read_to_end(&mut raw).is_err() {
        return;
    }
    let body = strip_bom(&raw);
    if body.iter().all(u8::is_ascii_whitespace) {
        return;
    }
    let python = env_nonempty("CORDON_PYTHON").or(args.python.clone());
    let run_root = args.run_root.as_deref();

    if is_start(body) {
        run_python(python.as_deref(), &["serve", "--ensure"], run_root, body);
        return;
    }
    let port = env_nonempty("CORDON_PORT")
        .and_then(|p| p.trim().parse::<u16>().ok())
        .filter(|p| *p != 0)
        .unwrap_or(DEFAULT_PORT);
    let env_root = env_nonempty("CORDON_RUN_ROOT");
    let agent_pid = env_nonempty("CORDON_AGENT_PID").and_then(|p| p.trim().parse::<u32>().ok());
    let target = hook_target(run_root.or(env_root.as_deref()), agent_pid);
    if !delivered(post(port, &target, body)) {
        run_python(python.as_deref(), &["hook"], run_root, body);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread;

    fn strings(words: &[&str]) -> Vec<String> {
        words.iter().map(|w| w.to_string()).collect()
    }

    #[test]
    fn parses_flags_in_any_order_and_ignores_the_rest() {
        let args = parse_args(strings(&[
            "hook",
            "--python",
            "C:\\py.exe",
            "--run-root",
            "/r s",
            "--x",
        ]));
        assert_eq!(args.run_root.as_deref(), Some("/r s"));
        assert_eq!(args.python.as_deref(), Some("C:\\py.exe"));
        assert_eq!(parse_args(strings(&["--run-root"])), Args::default());
    }

    #[test]
    fn strips_a_utf8_bom() {
        assert_eq!(strip_bom(b"\xEF\xBB\xBF{}"), b"{}");
        assert_eq!(strip_bom(b"{}"), b"{}");
    }

    #[test]
    fn start_is_read_from_the_event_name_only() {
        assert!(is_start(br#"{"hook_event_name":"SessionStart"}"#));
        assert!(is_start(br#"{"hook_event_name":"on_session_start"}"#));
        assert!(is_start(br#"{"hook_event_name":"sessionStart"}"#));
        assert!(!is_start(
            br#"{"hook_event_name":"PreToolUse","tool_input":{"command":"SessionStart"}}"#
        ));
        assert!(!is_start(b"not json"));
    }

    #[test]
    fn quotes_windows_paths_for_parse_qs() {
        assert_eq!(quote("C:\\Users\\a b+c"), "C%3A%5CUsers%5Ca%20b%2Bc");
        assert_eq!(quote("/home/x/runs"), "/home/x/runs");
        assert_eq!(hook_target(None, None), "/hook");
        assert_eq!(
            hook_target(Some("/r"), Some(7)),
            "/hook?run_root=/r&agent_pid=7"
        );
    }

    /// One-shot daemon stand-in: returns the request it saw.
    fn serve_once(reply: &'static str) -> (u16, thread::JoinHandle<String>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let handle = thread::spawn(move || {
            let (mut conn, _) = listener.accept().unwrap();
            let mut seen = Vec::new();
            let mut chunk = [0u8; 1024];
            while !String::from_utf8_lossy(&seen).ends_with('}') {
                let n = conn.read(&mut chunk).unwrap();
                if n == 0 {
                    break;
                }
                seen.extend_from_slice(&chunk[..n]);
            }
            conn.write_all(reply.as_bytes()).unwrap();
            String::from_utf8(seen).unwrap()
        });
        (port, handle)
    }

    #[test]
    fn posts_with_protocol_header_and_reads_status() {
        let (port, server) = serve_once("HTTP/1.0 200 OK\r\nContent-Length: 0\r\n\r\n");
        let body = br#"{"hook_event_name":"PreToolUse"}"#;
        let result = post(port, "/hook?run_root=/r", body).unwrap();
        let request = server.join().unwrap();
        assert_eq!(result, Some(200));
        assert!(request.starts_with("POST /hook?run_root=/r HTTP/1.0\r\n"));
        assert!(request.contains("\r\nX-Cordon-Protocol: 1\r\n"));
        assert!(request.contains("\r\nContent-Type: application/json\r\n"));
        assert!(request.contains(&format!("\r\nContent-Length: {}\r\n", body.len())));
        assert!(request.ends_with(std::str::from_utf8(body).unwrap()));
    }

    #[test]
    fn mismatch_or_error_status_falls_back() {
        let (port, server) = serve_once("HTTP/1.0 426 Upgrade Required\r\n\r\n");
        let result = post(port, "/hook", b"{}");
        server.join().unwrap();
        assert_eq!(result.as_ref().ok(), Some(&Some(426)));
        assert!(!delivered(result));
    }

    #[test]
    fn unreachable_daemon_falls_back_fast() {
        let port = TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .port(); // closed again
        let started = std::time::Instant::now();
        let result = post(port, "/hook", b"{}");
        assert!(result.is_err());
        assert!(!delivered(result));
        assert!(started.elapsed() < Duration::from_secs(1));
    }

    #[test]
    fn non_http_reply_is_not_delivery() {
        let (port, server) = serve_once("garbage\r\n");
        let result = post(port, "/hook", b"{}");
        server.join().unwrap();
        assert!(!delivered(result));
        assert!(delivered(Ok(None)));
    }
}
