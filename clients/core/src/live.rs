//! Live mode: the microphone and the screen stream to the brain's realtime
//! model for as long as the session lasts, and its commands run as they come.

use std::io::{BufRead, IsTerminal, Read, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, Sender, SyncSender, channel, sync_channel};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::protocol::BrainEvent;
use crate::runner::Args;
use crate::session::Client;
use crate::transport::Transport;

const RATE: usize = 24_000;
/// 100 ms of PCM16 mono.
const CHUNK: usize = RATE / 5;
/// Opening a (Bluetooth) microphone makes a loud pop: drop the first second.
const SKIP: usize = RATE * 2;
/// The player's buffer and the room's echo outlast the audio by about this.
const TAIL: Duration = Duration::from_millis(500);

/// When the reply being played ends; `None` while nothing plays. The microphone
/// drops what it hears until then, so the model never hears itself (there is no
/// echo cancellation).
type Playing = Arc<Mutex<Option<Instant>>>;

fn still_playing(playing: &Playing) -> bool {
    playing
        .lock()
        .is_ok_and(|end| end.is_some_and(|end| Instant::now() < end + TAIL))
}

/// Add `bytes` of audio to what is queued for the player.
fn queue_playing(playing: &Playing, bytes: usize) {
    if let Ok(mut end) = playing.lock() {
        let now = Instant::now();
        let from = end.map_or(now, |end| end.max(now));
        *end = Some(from + Duration::from_secs_f64(bytes as f64 / (RATE * 2) as f64));
    }
}

/// The microphone process, stopped when the session ends.
struct Mic(Option<Child>);

impl Drop for Mic {
    fn drop(&mut self) {
        if let Some(c) = self.0.as_mut() {
            let _ = c.kill();
            let _ = c.wait();
        }
    }
}

fn pump_audio(mut from: impl Read, tx: SyncSender<Vec<u8>>, mut skip: usize, muted: Playing) {
    let mut chunk = vec![0u8; CHUNK];
    while from.read_exact(&mut chunk).is_ok() {
        if skip > 0 {
            skip = skip.saturating_sub(chunk.len());
            continue;
        }
        if still_playing(&muted) {
            continue;
        }
        // A full queue means the session is busy: drop audio, never block.
        if let Err(std::sync::mpsc::TrySendError::Disconnected(_)) = tx.try_send(chunk.clone()) {
            return;
        }
    }
}

/// The samples of a PCM16 24 kHz mono WAV.
fn wav_data(bytes: &[u8]) -> Result<Vec<u8>, String> {
    let bad = || "--mic-file needs a WAV (PCM16 24 kHz mono)".to_string();
    if bytes.len() < 12 || &bytes[..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err(bad());
    }
    let mut at = 12;
    let mut format_ok = false;
    while at + 8 <= bytes.len() {
        let size = u32::from_le_bytes(bytes[at + 4..at + 8].try_into().unwrap()) as usize;
        let body = &bytes[at + 8..bytes.len().min(at + 8 + size)];
        match &bytes[at..at + 4] {
            b"fmt " if body.len() >= 16 => {
                format_ok = body[..4] == [1, 0, 1, 0] && body[4..8] == (RATE as u32).to_le_bytes() && body[14] == 16;
            }
            b"data" if format_ok => return Ok(body.to_vec()),
            _ => {}
        }
        at += 8 + size + (size & 1);
    }
    Err(bad())
}

fn microphone(file: Option<&str>, muted: Playing) -> Result<(Mic, Receiver<Vec<u8>>), String> {
    let (tx, rx) = sync_channel(600); // one minute
    if let Some(path) = file {
        let data = wav_data(&std::fs::read(path).map_err(|e| format!("{path}: {e}"))?)?;
        // Real time, two seconds of quiet first, then quiet until the end.
        std::thread::spawn(move || {
            let mut chunks = data.chunks(CHUNK);
            for i in 0u64.. {
                let mut chunk = if i < 20 {
                    Vec::new()
                } else {
                    chunks.next().unwrap_or_default().to_vec()
                };
                chunk.resize(CHUNK, 0);
                if tx.send(chunk).is_err() {
                    return;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
        });
        return Ok((Mic(None), rx));
    }
    let mut child = Command::new("pw-record")
        .args([
            "--rate",
            "24000",
            "--channels",
            "1",
            "--format",
            "s16",
            "--container",
            "raw",
            "-",
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("cannot open the microphone (pw-record): {e}"))?;
    let out = child.stdout.take().ok_or("pw-record: no output")?;
    std::thread::spawn(move || pump_audio(out, tx, SKIP, muted));
    Ok((Mic(Some(child)), rx))
}

/// The model's voice. A thread of its own writes it to the player, so a full
/// pipe never stalls the session; an interruption kills the player, which drops
/// whatever it had buffered.
struct Speaker {
    tx: Sender<(u64, Vec<u8>)>,
    generation: Arc<AtomicU64>,
    player: Arc<Mutex<Option<Child>>>,
    playing: Playing,
}

impl Speaker {
    fn new(playing: Playing) -> Speaker {
        let (tx, rx) = channel::<(u64, Vec<u8>)>();
        let generation = Arc::new(AtomicU64::new(0));
        let player: Arc<Mutex<Option<Child>>> = Arc::default();
        let (current, slot) = (generation.clone(), player.clone());
        std::thread::spawn(move || {
            let mut pipe: Option<(u64, ChildStdin)> = None;
            for (made, audio) in rx {
                if made != current.load(Ordering::SeqCst) {
                    continue; // said before an interruption
                }
                if pipe.as_ref().is_none_or(|(g, _)| *g != made) {
                    pipe = start_player(&slot).map(|stdin| (made, stdin));
                }
                if let Some((_, stdin)) = pipe.as_mut() {
                    if stdin.write_all(&audio).is_err() {
                        pipe = None;
                    }
                }
            }
        });
        Speaker {
            tx,
            generation,
            player,
            playing,
        }
    }

    fn play(&self, audio: Vec<u8>) {
        queue_playing(&self.playing, audio.len());
        let _ = self.tx.send((self.generation.load(Ordering::SeqCst), audio));
    }

    fn stop(&self) {
        self.generation.fetch_add(1, Ordering::SeqCst);
        if let Ok(mut slot) = self.player.lock() {
            kill(&mut slot);
        }
        if let Ok(mut end) = self.playing.lock() {
            *end = None;
        }
    }
}

impl Drop for Speaker {
    fn drop(&mut self) {
        self.stop();
    }
}

fn kill(slot: &mut Option<Child>) {
    if let Some(mut child) = slot.take() {
        let _ = child.kill();
        let _ = child.wait();
    }
}

fn start_player(slot: &Mutex<Option<Child>>) -> Option<ChildStdin> {
    let mut slot = slot.lock().ok()?;
    kill(&mut slot);
    let mut child = Command::new("aplay")
        .args(["-q", "-t", "raw", "-f", "S16_LE", "-r", "24000", "-c", "1", "-"])
        .stdin(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let stdin = child.stdin.take();
    *slot = Some(child);
    stdin
}

/// The terminal is often the focused window, so what freefall types can land in
/// it and come back as a "typed" request. A line is only read at Enter: one
/// that arrives right after freefall pressed Enter is its own.
#[derive(Default)]
struct Echo {
    entered: Option<Instant>,
}

impl Echo {
    fn posted(&mut self, command: &str) {
        let verb = command.trim();
        let enter = verb == "press enter" || verb == "press return";
        if enter || (verb.starts_with("type ") && verb.contains("\\n")) {
            self.entered = Some(Instant::now());
        }
    }

    fn is_own(&self) -> bool {
        self.entered.is_some_and(|at| at.elapsed() < Duration::from_secs(3))
    }
}

/// Lines the user types while the session runs (only from a terminal).
fn keyboard() -> Receiver<String> {
    let (tx, rx) = sync_channel(16);
    if std::io::stdin().is_terminal() {
        std::thread::spawn(move || {
            for line in std::io::stdin().lock().lines().map_while(Result::ok) {
                let line = line.trim().to_string();
                if !line.is_empty() && tx.send(line).is_err() {
                    return;
                }
            }
        });
    }
    rx
}

/// Words arrive as growing text: print each turn once, when it is complete.
#[derive(Default)]
struct Transcript {
    user: String,
    agent: String,
    /// The reply last printed: the brain can finish one turn twice.
    replied: String,
}

impl Transcript {
    fn flush(&mut self, output: &mut dyn FnMut(String)) {
        let user = std::mem::take(&mut self.user);
        if !user.trim().is_empty() {
            self.replied.clear();
            output(format!("🗣  bạn: {}", user.trim()));
        }
        let agent = std::mem::take(&mut self.agent);
        if !agent.trim().is_empty() && agent.trim() != self.replied {
            self.replied = agent.trim().to_string();
            output(format!("🤖 freefall: {}", self.replied));
        }
    }
}

pub fn run<T: Transport>(c: &mut Client<T>, a: &Args, output: &mut dyn FnMut(String)) -> Result<(), String> {
    c.start_live(a.live_provider.as_deref(), a.speak)?;
    let deadline = Instant::now() + Duration::from_secs(30);
    let provider = loop {
        if Instant::now() >= deadline {
            return Err("the live model did not answer in time".into());
        }
        c.poll_user()?;
        if c.stopped() {
            return Ok(());
        }
        match c.pump(Duration::from_millis(100))? {
            Some(BrainEvent::LiveState(s)) if s.on => break s.provider.unwrap_or_default(),
            Some(BrainEvent::LiveState(s)) => {
                return Err(format!("live mode did not start: {}", s.error.unwrap_or_default()));
            }
            Some(BrainEvent::Error(e)) => output(format!("lỗi {}: {}", e.code, e.message)),
            _ => {}
        }
    };
    let playing = Playing::default();
    // With --barge-in the microphone watches a clock nothing ever sets.
    let muted = if a.barge_in {
        Playing::default()
    } else {
        playing.clone()
    };
    let (_mic, rx) = microphone(a.mic_file.as_deref(), muted)?;
    c.set_mic(rx);
    output(format!(
        "🎙  Live ({provider}): cứ nói, hoặc gõ yêu cầu rồi Enter. Dừng bằng phím tắt dừng hoặc Ctrl+C."
    ));
    let acts = !a.mode.posts_nothing();
    if !acts {
        output(format!(
            "⚠️  Chế độ {}: chỉ in lệnh, KHÔNG click hay gõ. Bỏ --mode để thao tác thật.",
            a.mode.as_str()
        ));
    }
    let typed = keyboard();
    let speaker = a.speak.then(|| Speaker::new(playing));
    if a.speak && !a.barge_in && a.mic_file.is_none() {
        output("🔇 Mic tạm tắt khi freefall đang đọc. Đeo tai nghe thì thêm --barge-in để chen ngang.".into());
    }
    let mut echo = Echo::default();

    let budget = Duration::from_secs(a.seconds);
    let idle = Duration::from_secs(a.idle);
    let start = Instant::now();
    let mut active = Instant::now();
    let mut last_frame = Instant::now();
    let mut words = Transcript::default();
    let mut shown = 0;
    let mut heard = Instant::now();
    let why = loop {
        c.poll_user()?;
        if c.stopped() {
            break "bạn bấm dừng";
        }
        if start.elapsed() >= budget {
            break "hết thời gian (--seconds)";
        }
        if !idle.is_zero() && active.elapsed() >= idle {
            break "im lặng quá lâu (--idle)";
        }
        if let Ok(line) = typed.try_recv() {
            if echo.is_own() {
                output(format!("(bỏ qua chữ freefall tự gõ vào terminal: {line})"));
                continue;
            }
            active = Instant::now();
            words.flush(output);
            output(format!("⌨  bạn: {line}"));
            c.send_text(&line)?;
        }
        // A turn the model answers with no action never gets a final mark:
        // show what was heard once it stops growing.
        if heard.elapsed() >= Duration::from_millis(1500) {
            words.flush(output);
            heard = Instant::now();
        }
        let event = c.pump(Duration::from_millis(50))?;
        for audio in c.take_voice() {
            active = Instant::now();
            if let Some(speaker) = &speaker {
                speaker.play(audio);
            }
        }
        match event {
            Some(BrainEvent::LiveState(s)) if !s.on => {
                words.flush(output);
                return Err(format!("live session ended: {}", s.error.unwrap_or_default()));
            }
            Some(BrainEvent::LiveTranscript(t)) => {
                active = Instant::now();
                heard = active;
                if t.role == "user" {
                    if !words.agent.is_empty() {
                        words.flush(output);
                    }
                    words.user = t.text;
                } else {
                    words.agent = t.text;
                    if t.r#final {
                        words.flush(output);
                    }
                }
            }
            Some(BrainEvent::LiveActivity { interrupted }) => {
                active = Instant::now();
                if let (true, Some(speaker)) = (interrupted, &speaker) {
                    speaker.stop();
                }
            }
            Some(BrainEvent::Say(s)) => output(format!("💬 {}", s.text)),
            Some(BrainEvent::TaskUpdated(t)) if t.state == "done" || t.state == "stopped" => {
                let state = if t.state == "done" { "xong" } else { "đã dừng" };
                output(format!("việc đã gõ: {state}"));
            }
            Some(BrainEvent::Error(e)) => output(format!("lỗi {}: {}", e.code, e.message)),
            Some(BrainEvent::Commands(batch)) => {
                active = Instant::now();
                words.flush(output);
                for cmd in &batch.cmds {
                    if acts {
                        echo.posted(&cmd.line);
                    }
                    let result = c.results[shown..].iter().find(|r| r.cmd_id == cmd.cmd_id);
                    match result.and_then(|r| r.error.as_deref()) {
                        Some(why) => output(format!("✗ {} ({why})", cmd.line)),
                        None if acts => output(format!("✓ {}", cmd.line)),
                        None => output(format!("○ {} (không thực hiện)", cmd.line)),
                    }
                }
                shown = c.results.len();
            }
            _ => {}
        }
        if c.confirming() {
            active = Instant::now();
        }
        if last_frame.elapsed() >= Duration::from_secs(1) {
            c.capture_once()?;
            last_frame = Instant::now();
        }
    };
    words.flush(output);
    c.close_dialog()?;
    c.stop_live()?;
    output(format!("dừng: {why}"));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wav(rate: u32, data: &[u8]) -> Vec<u8> {
        let mut w = b"RIFF\0\0\0\0WAVEfmt \x10\0\0\0\x01\0\x01\0".to_vec();
        w.extend(rate.to_le_bytes());
        w.extend((rate * 2).to_le_bytes());
        w.extend([2, 0, 16, 0]);
        w.extend(b"data");
        w.extend((data.len() as u32).to_le_bytes());
        w.extend(data);
        w
    }

    #[test]
    fn wav_must_be_24k_mono_pcm16() {
        assert_eq!(wav_data(&wav(24_000, &[1, 2, 3, 4])).unwrap(), vec![1, 2, 3, 4]);
        assert!(wav_data(&wav(16_000, &[1, 2])).is_err());
        assert!(wav_data(b"nope").is_err());
    }

    #[test]
    fn the_microphone_pop_is_dropped() {
        let (tx, rx) = sync_channel(10);
        let mut audio = vec![9u8; SKIP];
        audio.extend(vec![1u8; CHUNK]);
        pump_audio(audio.as_slice(), tx, SKIP, Playing::default());
        assert_eq!(rx.iter().collect::<Vec<_>>(), vec![vec![1u8; CHUNK]]);
    }

    #[test]
    fn the_microphone_is_deaf_while_the_reply_plays() {
        let playing = Playing::default();
        queue_playing(&playing, RATE * 2 * 5); // five seconds of audio
        let (tx, rx) = sync_channel(10);
        pump_audio(vec![1u8; CHUNK * 3].as_slice(), tx, 0, playing.clone());
        assert_eq!(rx.iter().count(), 0);

        *playing.lock().unwrap() = Some(Instant::now() - TAIL * 2); // finished
        let (tx, rx) = sync_channel(10);
        pump_audio(vec![1u8; CHUNK * 3].as_slice(), tx, 0, playing);
        assert_eq!(rx.iter().count(), 3);
    }

    #[test]
    fn replies_queue_one_after_another() {
        let playing = Playing::default();
        let started = Instant::now();
        queue_playing(&playing, RATE * 2);
        queue_playing(&playing, RATE * 2);
        assert!(playing.lock().unwrap().unwrap() >= started + Duration::from_secs(2));
    }

    #[test]
    fn only_lines_right_after_its_own_enter_are_dropped() {
        let mut echo = Echo::default();
        echo.posted("type \"Telegram\"");
        echo.posted("press cmd");
        assert!(!echo.is_own());
        echo.posted("press enter");
        assert!(echo.is_own());
    }

    #[test]
    fn each_turn_is_printed_once() {
        let mut t = Transcript {
            user: "mở trình duyệt".into(),
            agent: "xong".into(),
            ..Default::default()
        };
        let mut lines = Vec::new();
        t.flush(&mut |l| lines.push(l));
        t.agent = "xong".into();
        t.flush(&mut |l| lines.push(l));
        assert_eq!(lines, vec!["🗣  bạn: mở trình duyệt", "🤖 freefall: xong"]);
    }
}
