//! Typing by pasting, for Wayland drive mode.
//!
//! Sending text as one key per character breaks on a real desktop: an input
//! method (IBus Unikey, Telex) rewrites the letters ("see" becomes "sê"), and
//! characters that are not on the keyboard layout ("à", "ạ") are dropped.
//! Pasting puts the exact text in the focused field. The clipboard is put
//! back afterwards. `FREEFALL_TYPE=keys` keeps the old per-key typing.

use std::io::Write;
use std::process::{Command, Stdio};
use std::time::Duration;

#[derive(Debug, Clone, PartialEq)]
pub enum Segment {
    /// Text to paste.
    Paste(String),
    /// A key to press and release (Return, Tab): never pasted.
    Key(u32),
}

pub fn segments(text: &str) -> Result<Vec<Segment>, String> {
    let mut out = Vec::new();
    let mut run = String::new();
    for c in text.chars() {
        let key = match c {
            '\n' => Some(0xff0d),
            '\t' => Some(0xff09),
            _ if c.is_control() => return Err("bad_command: control character in text".into()),
            _ => None,
        };
        match key {
            Some(k) => {
                if !run.is_empty() {
                    out.push(Segment::Paste(std::mem::take(&mut run)));
                }
                out.push(Segment::Key(k));
            }
            None => run.push(c),
        }
    }
    if !run.is_empty() {
        out.push(Segment::Paste(run));
    }
    Ok(out)
}

/// Whether to type by pasting: wl-clipboard is installed and not opted out.
pub fn enabled() -> bool {
    std::env::var("FREEFALL_TYPE").map_or(true, |v| v != "keys")
        && Command::new("wl-copy")
            .arg("--version")
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .is_ok_and(|s| s.success())
}

fn copy(bytes: &[u8], primary: bool) -> Result<(), String> {
    // Without a focusable surface (GNOME's overview is up) wl-copy waits
    // forever, so it gets a time limit.
    let mut cmd = Command::new("timeout");
    cmd.args(["3", "wl-copy"]);
    if primary {
        cmd.arg("--primary");
    }
    // wl-copy forks to serve the selection: the parent exits at once. No pipes
    // for output, or the forked server would keep them open.
    let mut child = cmd
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("wl-copy: {e}"))?;
    child
        .stdin
        .take()
        .ok_or("wl-copy: no stdin")?
        .write_all(bytes)
        .map_err(|e| format!("wl-copy: {e}"))?;
    let status = child.wait().map_err(|e| format!("wl-copy: {e}"))?;
    if status.success() {
        Ok(())
    } else {
        Err("could not set the clipboard (is the Activities overview open?)".into())
    }
}

/// The user's clipboard text, if it holds text.
fn saved() -> Option<Vec<u8>> {
    let out = Command::new("timeout")
        .args(["1", "wl-paste", "--no-newline", "--type", "text"])
        .stderr(Stdio::null())
        .output()
        .ok()?;
    out.status.success().then_some(out.stdout)
}

fn restore(previous: Option<Vec<u8>>) {
    let done = match previous {
        Some(bytes) => copy(&bytes, false),
        // Nothing textual to put back: do not leave the typed text behind.
        None => Command::new("timeout")
            .args(["3", "wl-copy", "--clear"])
            .status()
            .map(|_| ())
            .map_err(|e| e.to_string()),
    };
    let _ = done;
    let _ = Command::new("timeout")
        .args(["3", "wl-copy", "--primary", "--clear"])
        .status();
}

/// Put `text` on both selections, call `press_paste` (Shift+Insert), then
/// put the user's clipboard back.
pub fn paste(text: &str, press_paste: impl FnOnce() -> Result<(), String>) -> Result<(), String> {
    let previous = saved();
    let result = copy(text.as_bytes(), false)
        .and_then(|()| copy(text.as_bytes(), true))
        .and_then(|()| {
            std::thread::sleep(Duration::from_millis(120));
            press_paste()
        });
    // The app reads the clipboard after the key press: give it time.
    std::thread::sleep(Duration::from_millis(350));
    restore(previous);
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn newlines_and_tabs_are_keys_and_the_rest_is_pasted() {
        assert_eq!(
            segments("xin chào\nbạn\t!").unwrap(),
            vec![
                Segment::Paste("xin chào".into()),
                Segment::Key(0xff0d),
                Segment::Paste("bạn".into()),
                Segment::Key(0xff09),
                Segment::Paste("!".into()),
            ]
        );
        assert!(segments("").unwrap().is_empty());
        assert!(segments("a\u{7}").is_err());
    }

    /// Touches the real clipboard: `cargo test -p freefall-linux -- --ignored`.
    #[test]
    #[ignore = "needs a Wayland session with wl-clipboard"]
    fn the_text_is_offered_and_the_clipboard_comes_back() {
        let get = |args: &[&str]| Command::new("wl-paste").args(args).output().unwrap().stdout;
        copy("trước đó".as_bytes(), false).unwrap();
        paste("xin chào bạn", || {
            assert_eq!(get(&["--no-newline"]), "xin chào bạn".as_bytes());
            assert_eq!(get(&["--no-newline", "--primary"]), "xin chào bạn".as_bytes());
            Ok(())
        })
        .unwrap();
        assert_eq!(get(&["--no-newline"]), "trước đó".as_bytes());
    }
}
