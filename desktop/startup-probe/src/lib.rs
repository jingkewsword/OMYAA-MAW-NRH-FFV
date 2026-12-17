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
    Wait,
    Timeout(bool),
    Exited {
        python: bool,
        js_error: bool,
        code: i32,
    },
}

fn state(path: &Path, exit: Option<i32>, elapsed: Duration) -> State {
    let python = path.join("python-entry").is_file();
    if let Some(code) = exit {
        return State::Exited {
            python,
            js_error: path.join("launcher-init-error").is_file(),
            code,
        };
    }
    if path.join("launcher-ready").is_file() {
        return State::Ready;
    }
    if elapsed >= TIMEOUT {
        State::Timeout(python)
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
        for marker in ["python-entry", "launcher-ready", "launcher-init-error"] {
            let _ = fs::remove_file(self.0.join(marker));
        }
        let _ = fs::remove_dir(&self.0);
    }
}

fn run(app: &Path, retry: bool) -> io::Result<bool> {
    let attempt = Attempt::create()?;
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
    let mut started = Instant::now();
    loop {
        let exit = child.try_wait()?.map(|status| status.code().unwrap_or(-1));
        match state(&attempt.0, exit, started.elapsed()) {
            State::Ready => return Ok(true),
            State::Wait => thread::sleep(Duration::from_millis(150)),
            State::Timeout(python) => {
                let stage = if attempt.0.join("launcher-init-error").is_file() {
                    "Launcher 前端初始化失败。请查看 MAW 日志。"
                } else if python {
                    "Python 已进入 MAW，但还没确认 Launcher 可用。"
                } else {
                    "尚未收到 MAW 的 Python 启动信号。"
                };
                if !present(
                    &format!(
                        "{stage}\n\n检查时 MAW 进程仍在运行。是否再等 30 秒？选“否”仅结束这次诊断，不关闭 MAW。"
                    ),
                    true,
                ) {
                    return Ok(true);
                }
                started = Instant::now();
            }
            State::Exited { code: 0, .. } => return Ok(true),
            State::Exited {
                python,
                js_error,
                code,
            } => {
                let stage = if js_error {
                    "Launcher 前端初始化失败。"
                } else if python {
                    "Python 已启动，Launcher 未就绪就退出了。"
                } else {
                    "MAW 未到达 Python 入口就退出了。"
                };
                let mut body = format!(
                    "{stage}\n退出码：0x{:08X}（{}）\n请保留这个错误码和已有的 MAW 日志。",
                    code as u32, code
                );
                if retry {
                    body.push_str("\n\n本次 MAW 已退出。要重开一次吗？");
                }
                if present(&body, retry) && retry {
                    return run(app, false);
                }
                return Ok(false);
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
            Ok(true) => 0,
            Ok(false) => 1,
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
        assert_eq!(state(&a.0, None, TIMEOUT), State::Timeout(false));
        assert_eq!(
            state(&a.0, Some(5), TIMEOUT),
            State::Exited {
                python: false,
                js_error: false,
                code: 5
            }
        );
        fs::write(a.0.join("python-entry"), []).unwrap();
        assert_eq!(state(&a.0, None, TIMEOUT), State::Timeout(true));
        fs::write(a.0.join("launcher-init-error"), []).unwrap();
        assert_eq!(
            state(&a.0, Some(9), TIMEOUT),
            State::Exited {
                python: true,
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
    }
}
