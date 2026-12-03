//! Talks to the Python engine (engine.py) over JSON lines on stdin/stdout — the same protocol the
//! macOS SwiftUI app uses. The engine runs the model, the tools and all the harness guards.

use serde_json::Value;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{channel, Receiver};
use std::thread;

pub struct Engine {
    child: Option<Child>,
    stdin: Option<ChildStdin>,
    pub events: Receiver<Value>,
    pub dir: PathBuf,
    pub start_error: Option<String>,
}

/// Where the engine (engine.py + its Python) lives. Override with LOCALPILOT_ENGINE_DIR.
pub fn engine_dir() -> PathBuf {
    if let Ok(d) = std::env::var("LOCALPILOT_ENGINE_DIR") {
        return PathBuf::from(d);
    }
    // The packaged app: an "engine" folder with its own Python, next to the app (Windows/Linux zip)
    // or in LocalPilot.app/Contents/Resources (macOS).
    if let Some(exe_dir) = std::env::current_exe().ok().and_then(|e| e.parent().map(|p| p.to_path_buf())) {
        for dir in [exe_dir.join("engine"), exe_dir.join("../Resources/engine")] {
            if dir.join("engine.py").exists() {
                return dir;
            }
        }
    }
    // macOS: the runtime build_app.sh installs. Other systems: next to the app's data folder.
    let base = dirs::data_dir().unwrap_or_else(|| PathBuf::from("."));
    if cfg!(target_os = "macos") {
        base.join("MiniClaude").join("runtime")
    } else {
        base.join("localpilot").join("runtime")
    }
}

fn python_in(dir: &PathBuf) -> PathBuf {
    // a Python shipped inside the engine folder (the Windows zip) wins over a .venv
    let bundled = if cfg!(windows) { dir.join("python").join("python.exe") } else { dir.join("python").join("bin").join("python3") };
    if bundled.exists() {
        return bundled;
    }
    if cfg!(windows) {
        dir.join(".venv").join("Scripts").join("python.exe")
    } else {
        dir.join(".venv").join("bin").join("python")
    }
}

pub fn log_path() -> PathBuf {
    std::env::temp_dir().join("localpilot-engine.log")
}

impl Engine {
    pub fn start(repaint: impl Fn() + Send + 'static) -> Engine {
        let dir = engine_dir();
        let (tx, rx) = channel();
        let python = python_in(&dir);
        let script = dir.join("engine.py");
        if !python.exists() || !script.exists() {
            return Engine {
                child: None,
                stdin: None,
                events: rx,
                start_error: Some(format!(
                    "Engine not found in {}. Keep the \"engine\" folder next to the app, run build_app.sh on macOS, or set LOCALPILOT_ENGINE_DIR.",
                    dir.display()
                )),
                dir,
            };
        }
        let log = std::fs::File::create(log_path()).ok();
        let mut cmd = Command::new(&python);
        cmd.arg("-u")
            .arg(&script)
            .current_dir(&dir)
            .env("PYTHONUNBUFFERED", "1")
            .env("TOKENIZERS_PARALLELISM", "false")
            .env("PYTHONUTF8", "1") // UTF-8 files and pipes on Windows too
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(match log {
                Some(f) => Stdio::from(f),
                None => Stdio::null(),
            });
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW: no console window for the engine
        }
        match cmd.spawn() {
            Ok(mut child) => {
                let stdout = child.stdout.take().expect("stdout");
                let stdin = child.stdin.take();
                thread::spawn(move || {
                    for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                        if let Ok(v) = serde_json::from_str::<Value>(&line) {
                            if tx.send(v).is_err() {
                                break;
                            }
                            repaint();
                        }
                    }
                    let _ = tx.send(serde_json::json!({"type": "engine_exit"}));
                    repaint();
                });
                Engine { child: Some(child), stdin, events: rx, dir, start_error: None }
            }
            Err(e) => Engine {
                child: None,
                stdin: None,
                events: rx,
                start_error: Some(format!("Could not start the engine: {e}")),
                dir,
            },
        }
    }

    pub fn send(&mut self, cmd: Value) {
        if let Some(stdin) = self.stdin.as_mut() {
            let mut line = cmd.to_string();
            line.push('\n');
            let _ = stdin.write_all(line.as_bytes());
            let _ = stdin.flush();
        }
    }
}

impl Drop for Engine {
    fn drop(&mut self) {
        self.stdin = None; // closing stdin makes the engine shut down (and stop llama/tunnels)
        if let Some(mut c) = self.child.take() {
            for _ in 0..30 {
                if let Ok(Some(_)) = c.try_wait() {
                    return;
                }
                thread::sleep(std::time::Duration::from_millis(100));
            }
            let _ = c.kill();
        }
    }
}
