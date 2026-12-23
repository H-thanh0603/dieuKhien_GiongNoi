//! What push-to-talk does around a request, when the terminal is out of sight:
//! the speakers are turned down while the microphone listens, and a desktop
//! notification says what is happening.

use std::process::{Child, Command, Stdio};

/// The share of the volume left while listening.
const DUCKED: &str = "0.25";

/// A shell of its own holds the old volume and restores it when its input
/// closes: on release, and also if this process is killed (Ctrl+C included,
/// which is why it ignores the signal).
const DUCK: &str = r#"
trap '' INT TERM HUP
old=$("$1" get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null | awk '{print $2}')
[ -n "$old" ] || exit 0
low=$(awk -v v="$old" -v k="$2" 'BEGIN { printf "%.3f", v * k }')
sleep 0.15
"$1" set-volume @DEFAULT_AUDIO_SINK@ "$low"
cat >/dev/null
"$1" set-volume @DEFAULT_AUDIO_SINK@ "$old"
"#;

/// Turned down for as long as this lives.
pub struct Duck(Child);

impl Duck {
    pub fn start() -> Option<Duck> {
        Duck::with(&std::env::var("FREEFALL_WPCTL").unwrap_or_else(|_| "wpctl".into()))
    }

    fn with(wpctl: &str) -> Option<Duck> {
        Command::new("sh")
            .args(["-c", DUCK, "duck", wpctl, DUCKED])
            .env("LC_ALL", "C")
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .ok()
            .map(Duck)
    }
}

impl Drop for Duck {
    fn drop(&mut self) {
        drop(self.0.stdin.take());
        let _ = self.0.wait();
    }
}

/// One notification, rewritten as the request goes along.
pub struct Toast {
    program: String,
    id: Option<String>,
    heard: String,
}

impl Toast {
    pub fn new() -> Toast {
        Toast::with(std::env::var("FREEFALL_NOTIFY").unwrap_or_else(|_| "notify-send".into()))
    }

    fn with(program: String) -> Toast {
        Toast {
            program,
            id: None,
            heard: String::new(),
        }
    }

    /// The notification's text for a terminal line, if that line is one to show.
    fn body(&mut self, line: &str) -> Option<String> {
        if line.starts_with("🎤") {
            self.heard.clear();
        } else if line.starts_with("🗣") {
            self.heard = line.to_string();
        }
        let shown = ["🎤", "⏳", "🗣", "🤖", "💬", "✗", "lỗi", "dừng:"];
        if !shown.iter().any(|start| line.starts_with(start)) {
            return None;
        }
        let text = if self.heard.is_empty() || line == self.heard {
            line.to_string()
        } else {
            format!("{}\n{line}", self.heard)
        };
        // The shell reads markup in the body.
        Some(text.replace('<', "‹").chars().take(300).collect())
    }

    pub fn line(&mut self, line: &str) {
        let Some(body) = self.body(line) else { return };
        let mut command = Command::new(&self.program);
        command.args(["-a", "Freefall", "-p", "-h", "int:transient:1"]);
        if let Some(id) = &self.id {
            command.args(["-r", id]);
        }
        let Ok(out) = command.args(["--", "Freefall", &body]).stderr(Stdio::null()).output() else {
            return;
        };
        let id = String::from_utf8_lossy(&out.stdout).trim().to_string();
        if !id.is_empty() && id.bytes().all(|b| b.is_ascii_digit()) {
            self.id = Some(id);
        }
    }
}

impl Default for Toast {
    fn default() -> Toast {
        Toast::new()
    }
}

#[cfg(all(test, unix))]
mod tests {
    use std::io::Write;
    use std::os::unix::fs::PermissionsExt;
    use std::path::PathBuf;

    use super::*;

    /// A stand-in program that records its arguments and prints `out`.
    fn stub(name: &str, out: &str) -> (PathBuf, PathBuf) {
        let dir = std::env::temp_dir().join(format!("freefall-{name}-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let (program, log) = (dir.join("stub"), dir.join("log"));
        let _ = std::fs::remove_file(&log);
        let mut file = std::fs::File::create(&program).unwrap();
        writeln!(file, "#!/bin/sh\necho \"$*\" >> {}\necho '{out}'", log.display()).unwrap();
        std::fs::set_permissions(&program, std::fs::Permissions::from_mode(0o755)).unwrap();
        (program, log)
    }

    #[test]
    fn the_volume_goes_down_and_comes_back() {
        let (wpctl, log) = stub("duck", "Volume: 0.60");
        let duck = Duck::with(wpctl.to_str().unwrap()).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(600));
        drop(duck);
        let calls = std::fs::read_to_string(log).unwrap();
        assert_eq!(
            calls.lines().collect::<Vec<_>>(),
            vec![
                "get-volume @DEFAULT_AUDIO_SINK@",
                "set-volume @DEFAULT_AUDIO_SINK@ 0.150",
                "set-volume @DEFAULT_AUDIO_SINK@ 0.60",
            ]
        );
    }

    #[test]
    fn one_notification_is_rewritten() {
        let (notify, log) = stub("toast", "7");
        let mut toast = Toast::with(notify.to_str().unwrap().into());
        toast.line("🎤 đang nghe…");
        toast.line("✓ press k"); // not worth a notification
        toast.line("🗣  bạn: dừng video");
        toast.line("🤖 freefall: <b>xong");
        let calls = std::fs::read_to_string(log).unwrap();
        assert_eq!(calls.matches("-a Freefall").count(), 3);
        assert_eq!(calls.matches("-r 7").count(), 2);
        assert!(calls.contains("bạn: dừng video\n🤖 freefall: ‹b>xong"));
    }
}
