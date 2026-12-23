//! The live mode's terminal: lines a person can read at a glance. The lines
//! themselves stay as the notifications read them; only the terminal changes.

use crate::protocol::Mode;

const RESET: &str = "\x1b[0m";
const RED: &str = "\x1b[31m";
const GREEN: &str = "\x1b[32m";
const YELLOW: &str = "\x1b[33m";
const CYAN: &str = "\x1b[36m";
const BOLD: &str = "\x1b[1m";
const DIM: &str = "\x1b[2m";

fn paint(color: bool, code: &str, text: &str) -> String {
    if color {
        format!("{code}{text}{RESET}")
    } else {
        text.to_string()
    }
}

/// What a session looks like when it starts.
pub fn header(ptt: bool, mode: Mode, color: bool) -> String {
    let rule = paint(color, DIM, &"─".repeat(62));
    let (title, talk, stop) = if ptt {
        (
            "FREEFALL · bấm để nói",
            "giữ Ctrl+Alt+Space rồi nói (hoặc bấm một lần)",
            "Super+Esc hoặc Ctrl+C",
        )
    } else {
        (
            "FREEFALL · nghe liên tục",
            "cứ nói, không cần bấm phím (tốn hơn freefall-ptt)",
            "phím tắt dừng (Super+Esc) hoặc Ctrl+C",
        )
    };
    let sent = if ptt {
        "lời nói lúc bấm phím; ảnh màn hình khi lệnh cần xem"
    } else {
        "mic và toàn bộ màn hình, suốt phiên"
    };
    let mut out = format!(
        "\n{rule}\n  {}\n{rule}\n  Nói      {talk}\n  Gõ       gõ lệnh rồi Enter\n  Dừng     {stop}\n  Gửi đi   {sent} (Google)\n  Thử nói  \"mở YouTube\" · \"tạm dừng\" · \"cuộn xuống\"\n{rule}",
        paint(color, BOLD, title),
    );
    if mode.posts_nothing() {
        out.push('\n');
        out.push_str(&paint(
            color,
            YELLOW,
            &format!(
                "  CHẠY THỬ ({}): chỉ cho biết sẽ làm gì, không click hay gõ.",
                mode.as_str()
            ),
        ));
    }
    out
}

/// A command line of the brain in words: `press k` is "bấm phím k".
pub fn action(line: &str) -> String {
    let (verb, rest) = line.split_once(' ').unwrap_or((line, ""));
    match verb {
        "press" | "hold" => format!("bấm phím {rest}"),
        "type" | "el_type" => format!("gõ chữ {rest}"),
        "click" | "el_press" => format!("bấm chuột ({rest})"),
        "double" => format!("bấm đúp ({rest})"),
        "drag" => format!("kéo thả ({rest})"),
        "scroll" => format!("cuộn ({rest})"),
        "move" => format!("di chuột ({rest})"),
        "wait" => "chờ một chút".into(),
        _ => line.to_string(),
    }
}

/// One line as the terminal shows it.
pub fn style(line: &str, color: bool) -> String {
    let speaker = |name: &str, code: &str, words: &str| format!("  {} │ {words}", paint(color, code, name));
    if let Some(words) = line.strip_prefix("🗣  bạn: ") {
        format!("\n{}", speaker("Bạn", CYAN, words))
    } else if let Some(words) = line.strip_prefix("⌨  bạn: ") {
        format!("\n{} {}", speaker("Bạn", CYAN, words), paint(color, DIM, "(gõ)"))
    } else if let Some(words) = line.strip_prefix("🤖 freefall: ").or_else(|| line.strip_prefix("💬 ")) {
        speaker("Máy", GREEN, words)
    } else if line.starts_with("🎤") {
        format!("\n  {}", paint(color, RED, "● Đang nghe…"))
    } else if line.starts_with("⏳") {
        format!("  {}", paint(color, DIM, line))
    } else if line.starts_with('✓') {
        format!("      {}", paint(color, GREEN, line))
    } else if line.starts_with('✗') || line.starts_with("lỗi") {
        format!("      {}", paint(color, RED, line))
    } else if line.starts_with('○') {
        format!("      {}", paint(color, DIM, line))
    } else if let Some(why) = line.strip_prefix("dừng: ") {
        format!("\n  ■ Đã dừng: {why}")
    } else {
        format!("  {line}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lines_say_who_spoke_and_what_was_done() {
        assert_eq!(style("🗣  bạn: mở YouTube", false), "\n  Bạn │ mở YouTube");
        assert_eq!(style("🤖 freefall: dạ", false), "  Máy │ dạ");
        assert_eq!(style("💬 Đã mở x", false), "  Máy │ Đã mở x");
        assert_eq!(style("✓ bấm phím k", false), "      ✓ bấm phím k");
        assert_eq!(style("dừng: bạn bấm dừng", false), "\n  ■ Đã dừng: bạn bấm dừng");
        assert!(style("✗ x", true).contains(RED) && !style("✗ x", false).contains('\x1b'));
    }

    #[test]
    fn commands_read_as_words() {
        assert_eq!(action("press shift+."), "bấm phím shift+.");
        assert_eq!(action("click 593 695"), "bấm chuột (593 695)");
        assert_eq!(action("type \"chào\""), "gõ chữ \"chào\"");
        assert_eq!(action("open \"x\""), "open \"x\"");
    }

    #[test]
    fn the_header_says_how_to_talk_stop_and_what_leaves() {
        let ptt = header(true, Mode::Drive, false);
        assert!(ptt.contains("Ctrl+Alt+Space") && ptt.contains("Ctrl+C") && ptt.contains("Google"));
        assert!(!ptt.contains("CHẠY THỬ"));
        assert!(header(false, Mode::DryRun, false).contains("CHẠY THỬ (dry-run)"));
    }
}
