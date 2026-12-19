use std::{
    env, fs, io,
    path::{Path, PathBuf},
    process::Command,
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

const PROBE_ENV: &str = "MAW_STARTUP_PROBE_DIR";
const PROBE_ROOT_ENV: &str = "MAW_STARTUP_PROBE_ROOT";
const TIMEOUT: Duration = Duration::from_secs(30);

#[derive(Debug, PartialEq, Eq)]
enum State {
    Ready,
    ErrorReported,
    Wait,
    Timeout(Stage),
    Exited {
        stage: Stage,
        js_error: bool,
        code: i32,
    },
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Stage {
    BeforePython,
    Python,
    WebView,
    Page,
}

fn stage(path: &Path) -> Stage {
    if path.join("launcher-page-loaded").is_file() {
        Stage::Page
    } else if path.join("webview-starting").is_file() {
        Stage::WebView
    } else if path.join("python-entry").is_file() {
        Stage::Python
    } else {
        Stage::BeforePython
    }
}

fn stage_message(stage: Stage) -> &'static str {
    match stage {
        Stage::BeforePython => "尚未收到 MAW 的 Python 启动信号。",
        Stage::Python => "Python 已进入 MAW，正在准备 Launcher。",
        Stage::WebView => "已开始创建界面，尚未收到 Launcher 页面加载信号。",
        Stage::Page => "Launcher 页面已加载，尚未确认前端与 Python 桥初始化完成。",
    }
}

fn state(path: &Path, exit: Option<i32>, elapsed: Duration) -> State {
    // The Python boundary owns its existing error dialog and traceback. Do not
    // place a second native dialog over it, including while that dialog is open.
    if path.join("python-error-reported").is_file() {
        return State::ErrorReported;
    }
    if let Some(code) = exit {
        return State::Exited {
            stage: stage(path),
            js_error: path.join("launcher-init-error").is_file(),
            code,
        };
    }
    if path.join("launcher-ready").is_file() {
        return State::Ready;
    }
    if elapsed >= TIMEOUT {
        State::Timeout(stage(path))
    } else {
        State::Wait
    }
}

struct Attempt(PathBuf);
impl Attempt {
    fn create() -> io::Result<Self> {
        let root = env::temp_dir().canonicalize()?;
        let t = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        for i in 0..8 {
            let path = root.join(format!("maw-startup-probe-{}-{t}-{i}", std::process::id()));
            match fs::create_dir(&path) {
                Ok(()) => return Ok(Self(path)),
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(e),
            }
        }
        Err(io::Error::new(
            io::ErrorKind::AlreadyExists,
            "Could not allocate a startup attempt",
        ))
    }
}
impl Drop for Attempt {
    fn drop(&mut self) {
        for marker in [
            "python-entry", "webview-starting", "launcher-page-loaded",
            "launcher-ready", "launcher-init-error", "python-error-reported",
        ] {
            let _ = fs::remove_file(self.0.join(marker));
        }
        let _ = fs::remove_dir(&self.0);
    }
}

// None requests direct bootloader dispatch, only before a child is created.
fn run(app: &Path, retry: bool) -> io::Result<Option<bool>> {
    let attempt = match Attempt::create() {
        Ok(attempt) => attempt,
        Err(_) => return Ok(None),
    };
    let mut child = Command::new(app)
        .env(PROBE_ENV, &attempt.0)
        .env(
            PROBE_ROOT_ENV,
            attempt
                .0
                .parent()
                .expect("startup attempt must have a parent"),
        )
        .spawn()?;
    let started = Instant::now();
    loop {
        let exit = match child.try_wait() {
            Ok(status) => status.map(|status| status.code().unwrap_or(-1)),
            Err(_) => {
                // The child may still be alive. Never launch a replacement or
                // hold the executable in a diagnostic modal on this path.
                let _ = fs::write(attempt.0.join("observation.txt"), format!(
                    "MAW startup observation: worker state unavailable\nworker_pid={}\nThe worker was left running.\n",
                    child.id()
                ));
                return Ok(Some(true));
            }
        };
        match state(&attempt.0, exit, started.elapsed()) {
            State::Ready | State::ErrorReported => return Ok(Some(true)),
            State::Wait => thread::sleep(Duration::from_millis(150)),
            State::Timeout(last_stage) => {
                let stage = if attempt.0.join("launcher-init-error").is_file() {
                    "Launcher 前端报告初始化失败。请查看 MAW 日志。"
                } else {
                    stage_message(last_stage)
                };
                // A live worker can become usable while a modal is open, then
                // ask an installer to replace this same executable. Leave a
                // bounded observation receipt and release the supervisor image.
                // This is not readiness and not permission to install updates.
                let _ = fs::write(attempt.0.join("observation.txt"), format!(
                    "MAW startup observation: unconfirmed after 30 seconds\n{stage}\nworker_pid={}\nThe worker was left running.\n",
                    child.id()
                ));
                return Ok(Some(true));
            }
            State::Exited { code: 0, .. } => return Ok(Some(true)),
            State::Exited {
                stage: last_stage,
                js_error,
                code,
            } => {
                let stage = if js_error {
                    "Launcher 前端初始化失败。"
                } else {
                    stage_message(last_stage)
                };
                let mut body = format!(
                    "{stage}\nMAW 在就绪前退出。\n退出码：0x{:08X}（{}）\n请保留这个错误码和已有的 MAW 日志。",
                    code as u32, code
                );
                if retry {
                    body.push_str("\n\n本次 MAW 已退出。要重开一次吗？");
                }
                if present(&body, retry) && retry {
                    return run(app, false);
                }
                return Ok(Some(false));
            }
        }
    }
}

#[cfg(windows)]
fn present(message: &str, ask: bool) -> bool {
    #[link(name = "user32")]
    unsafe extern "system" {
        fn MessageBoxW(parent: isize, text: *const u16, title: *const u16, flags: u32) -> i32;
    }
    let utf16 = |s: &str| s.encode_utf16().chain([0]).collect::<Vec<_>>();
    let text = utf16(message);
    let title = utf16("MAW 启动诊断");
    // YESNO + default No for decisions; otherwise OK. No Python, GPU or WebView.
    let flags = if ask { 0x134 } else { 0x10 };
    // The NUL-terminated UTF-16 strings stay alive for the synchronous call.
    unsafe { MessageBoxW(0, text.as_ptr(), title.as_ptr(), flags) == 6 }
}

#[cfg(not(windows))]
fn present(message: &str, _ask: bool) -> bool {
    eprintln!("{message}");
    false
}

/// Called by the graphical bootloader before Python initialization. Explicit
/// CLI and worker commands keep their existing direct PyInstaller dispatch.
#[unsafe(no_mangle)]
pub extern "C" fn maw_startup_should_supervise(argc: std::ffi::c_int) -> std::ffi::c_int {
    i32::from(argc == 1 && env::var_os(PROBE_ENV).is_none())
}

/// Monitor the same executable. The per-attempt environment marker sends
/// its child straight through the original bootloader into Python.
#[unsafe(no_mangle)]
pub extern "C" fn maw_startup_supervise() -> std::ffi::c_int {
    std::panic::catch_unwind(|| {
        let result = env::current_exe().and_then(|app| run(&app, true));
        match result {
            Ok(Some(true)) => 0,
            Ok(Some(false)) => 1,
            // No worker was started: continue the original bootloader in this
            // process. A broken diagnostic temp directory must not block MAW.
            Ok(None) => -1,
            Err(e) => {
                present(&format!("无法完成 MAW 启动诊断。\n系统错误：{e}"), false);
                1
            }
        }
    })
    .unwrap_or(1)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn stages_require_real_markers_and_keep_exit_code() {
        let a = Attempt::create().unwrap();
        assert_eq!(state(&a.0, None, TIMEOUT), State::Timeout(Stage::BeforePython));
        assert_eq!(
            state(&a.0, Some(5), TIMEOUT),
            State::Exited {
                stage: Stage::BeforePython,
                js_error: false,
                code: 5
            }
        );
        fs::write(a.0.join("python-entry"), []).unwrap();
        assert_eq!(state(&a.0, None, TIMEOUT), State::Timeout(Stage::Python));
        fs::write(a.0.join("webview-starting"), []).unwrap();
        assert_eq!(state(&a.0, None, TIMEOUT), State::Timeout(Stage::WebView));
        fs::write(a.0.join("launcher-page-loaded"), []).unwrap();
        assert_eq!(state(&a.0, None, TIMEOUT), State::Timeout(Stage::Page));
        fs::write(a.0.join("launcher-init-error"), []).unwrap();
        assert_eq!(
            state(&a.0, Some(9), TIMEOUT),
            State::Exited {
                stage: Stage::Page,
                js_error: true,
                code: 9
            }
        );
        fs::write(a.0.join("launcher-ready"), []).unwrap();
        assert_eq!(state(&a.0, None, Duration::ZERO), State::Ready);
        assert!(matches!(
            state(&a.0, Some(9), Duration::ZERO),
            State::Exited { code: 9, .. }
        ));
        fs::write(a.0.join("python-error-reported"), []).unwrap();
        assert_eq!(state(&a.0, None, TIMEOUT), State::ErrorReported);
        assert_eq!(state(&a.0, Some(9), TIMEOUT), State::ErrorReported);
    }
}
