//! Live mode: the microphone and the screen stream to the brain's realtime
//! model for as long as the session lasts, and its commands run as they come.

use std::collections::VecDeque;
use std::io::{BufRead, IsTerminal, Read, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, Sender, SyncSender, TryRecvError, channel, sync_channel};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::feedback::{Duck, Toast};
use crate::protocol::BrainEvent;
use crate::runner::Args;
use crate::screen;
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

/// The talk shortcut (push-to-talk), written by the platform's shortcut thread.
pub struct TalkKey {
    /// The session wants one: the platform binds it.
    pub wanted: AtomicBool,
    /// The compositor bound keys to it.
    pub bound: AtomicBool,
    down: AtomicBool,
    presses: AtomicU64,
    listening: AtomicBool,
    /// How the last request ended, to show (and to see what the desktop sends).
    ended: Mutex<String>,
}

pub static TALK: TalkKey = TalkKey {
    wanted: AtomicBool::new(false),
    bound: AtomicBool::new(false),
    down: AtomicBool::new(false),
    presses: AtomicU64::new(0),
    listening: AtomicBool::new(false),
    ended: Mutex::new(String::new()),
};

impl TalkKey {
    pub fn press(&self) {
        self.down.store(true, Ordering::SeqCst);
        self.presses.fetch_add(1, Ordering::SeqCst);
    }

    pub fn release(&self) {
        self.down.store(false, Ordering::SeqCst);
    }
}

/// Chunks (100 ms each) that decide where a spoken request ends.
const HOLD: u32 = 5; // held this long: releasing ends it
const TAP_QUIET: u32 = 9; // after a tap, this much silence ends it
const HELD_QUIET: u32 = 25; // also while "held": a release may never arrive
const NOTHING_SAID: u32 = 60;
const LONGEST: u32 = 150;

/// Cuts one request out of the microphone: from a press of the talk key until
/// it is released, pressed again, or the speaker goes quiet.
#[derive(Default)]
struct Talk {
    seen: u64,
    /// Levels while idle: the room's noise.
    room: VecDeque<f64>,
    before: Vec<u8>,
    said: Vec<u8>,
    chunks: u32,
    quiet: u32,
    spoke: bool,
    released: bool,
    on: bool,
    ended: String,
}

fn level(chunk: &[u8]) -> f64 {
    let sum: f64 = chunk
        .chunks_exact(2)
        .map(|s| (f64::from(i16::from_le_bytes([s[0], s[1]])) / 32768.0).powi(2))
        .sum();
    (sum / (chunk.len() / 2).max(1) as f64).sqrt()
}

impl Talk {
    fn loud(&self, chunk: &[u8]) -> bool {
        let mut room: Vec<f64> = self.room.iter().copied().collect();
        room.sort_by(f64::total_cmp);
        let floor = room.get(room.len() / 5).copied().unwrap_or(0.0);
        level(chunk) > (floor * 1.8).clamp(0.004, 0.05)
    }

    /// One microphone chunk in; the whole request out once it ends.
    fn feed(&mut self, chunk: &[u8], down: bool, presses: u64) -> Option<Vec<u8>> {
        let pressed = presses != self.seen;
        self.seen = presses;
        if !self.on {
            if !pressed {
                self.room.push_back(level(chunk));
                if self.room.len() > 100 {
                    self.room.pop_front();
                }
                self.before = chunk.to_vec();
                return None;
            }
            self.on = true;
            self.said = std::mem::take(&mut self.before);
            (self.chunks, self.quiet, self.spoke, self.released) = (0, 0, false, false);
        }
        self.said.extend_from_slice(chunk);
        self.chunks += 1;
        if self.loud(chunk) {
            (self.spoke, self.quiet) = (true, 0);
        } else {
            self.quiet += 1;
        }
        let just_released = !down && !self.released;
        self.released |= !down;
        let held_and_let_go = just_released && self.chunks > HOLD;
        let pressed_again = pressed && self.chunks > HOLD;
        let allowed = if self.released { TAP_QUIET } else { HELD_QUIET };
        let done = held_and_let_go
            || pressed_again
            || (self.spoke && self.quiet >= allowed)
            || (!self.spoke && self.chunks >= NOTHING_SAID)
            || self.chunks >= LONGEST;
        if !done {
            return None;
        }
        self.on = false;
        let why = if held_and_let_go {
            "bạn thả phím"
        } else if pressed_again {
            "bấm lần nữa"
        } else if self.chunks >= LONGEST {
            "quá lâu"
        } else if self.spoke {
            "bạn ngừng nói"
        } else {
            "không nghe thấy gì"
        };
        let release = if self.released {
            ""
        } else {
            ", chưa thấy thả phím"
        };
        self.ended = format!("{:.1}s, {why}{release}", f64::from(self.chunks) / 10.0);
        Some(std::mem::take(&mut self.said))
    }
}

/// What the microphone thread does with each chunk.
struct Ear {
    muted: Playing,
    /// Push-to-talk: only requests are passed on.
    talk: Option<Talk>,
}

impl Ear {
    fn take(&mut self, chunk: &[u8]) -> Option<Vec<u8>> {
        if still_playing(&self.muted) {
            return None;
        }
        let Some(talk) = self.talk.as_mut() else {
            return Some(chunk.to_vec());
        };
        let presses = TALK.presses.load(Ordering::SeqCst);
        let out = talk.feed(chunk, TALK.down.load(Ordering::SeqCst), presses);
        if out.is_some()
            && let Ok(mut ended) = TALK.ended.lock()
        {
            ended.clone_from(&talk.ended);
        }
        TALK.listening.store(talk.on, Ordering::SeqCst);
        out
    }
}

/// A short tone: the terminal is usually not in sight when the key is pressed.
fn beep(pitch: f64) {
    let samples: Vec<u8> = (0..RATE / 14)
        .flat_map(|i| {
            {
                let t = i as f64 / RATE as f64;
                ((t * pitch * std::f64::consts::TAU).sin() * 6000.0).round() as i16
            }
            .to_le_bytes()
        })
        .collect();
    std::thread::spawn(move || {
        let slot = Mutex::new(None);
        if let Some(mut pipe) = start_player(&slot) {
            let _ = pipe.write_all(&samples);
        }
        if let Some(mut child) = slot.lock().ok().and_then(|mut s| s.take()) {
            let _ = child.wait();
        }
    });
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

fn pump_audio(mut from: impl Read, tx: SyncSender<Vec<u8>>, mut skip: usize, mut ear: Ear) {
    let mut chunk = vec![0u8; CHUNK];
    while from.read_exact(&mut chunk).is_ok() {
        if skip > 0 {
            skip = skip.saturating_sub(chunk.len());
            continue;
        }
        let Some(out) = ear.take(&chunk) else {
            continue;
        };
        // A full queue means the session is busy: drop audio, never block.
        if let Err(std::sync::mpsc::TrySendError::Disconnected(_)) = tx.try_send(out) {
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

fn microphone(file: Option<&str>, mut ear: Ear) -> Result<(Mic, Receiver<Vec<u8>>), String> {
    let (tx, rx) = sync_channel(600); // one minute
    if let Some(path) = file {
        let data = wav_data(&std::fs::read(path).map_err(|e| format!("{path}: {e}"))?)?;
        // Real time, two seconds of quiet first, then quiet until the end.
        std::thread::spawn(move || {
            let spoken = 20 + data.len().div_ceil(CHUNK) as u64;
            let mut chunks = data.chunks(CHUNK);
            for i in 0u64.. {
                let mut chunk = if i < 20 {
                    Vec::new()
                } else {
                    chunks.next().unwrap_or_default().to_vec()
                };
                chunk.resize(CHUNK, 0);
                // Push-to-talk with a file: the key is held while it plays.
                if i == 20 {
                    TALK.press();
                } else if i == spoken {
                    TALK.release();
                }
                let Some(chunk) = ear.take(&chunk) else {
                    std::thread::sleep(Duration::from_millis(100));
                    continue;
                };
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
    std::thread::spawn(move || pump_audio(out, tx, SKIP, ear));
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

/// Lines the user types while the session runs: from a terminal, or from a
/// window that drives this client through its input.
fn keyboard(window: bool) -> Receiver<String> {
    let (tx, rx) = sync_channel(16);
    if window || std::io::stdin().is_terminal() {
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
        let said = agent.trim();
        if !said.is_empty() && said != self.replied {
            // The brain sends the turn so far: print only what is new in it.
            let new = match said.strip_prefix(&self.replied) {
                Some(rest) if !self.replied.is_empty() => rest.trim_start(),
                _ => said,
            };
            output(format!("🤖 freefall: {new}"));
            self.replied = said.to_string();
        }
    }

    /// A new request: its reply is new even if it reads like the last one.
    fn next_request(&mut self) {
        self.replied.clear();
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
    if a.ptt && a.mic_file.is_none() && !TALK.bound.load(Ordering::SeqCst) {
        return Err("push-to-talk needs the talk shortcut, and none is bound (Wayland GlobalShortcuts)".into());
    }
    let talk = a.ptt.then(Talk::default);
    let (_mic, rx) = microphone(a.mic_file.as_deref(), Ear { muted, talk })?;
    c.set_mic(rx);
    let color = std::env::var_os("FREEFALL_COLOR").is_some_and(|v| v == "1");
    // A window reads the lines as they are and says the rest itself.
    let window = std::env::var_os("FREEFALL_UI").is_some_and(|v| v == "1");
    output(if window {
        "● sẵn sàng".into()
    } else {
        format!("{}\n  Model: {provider}", screen::header(a.ptt, a.mode, color))
    });
    let mut listening = false;
    let acts = !a.mode.posts_nothing();
    let typed = keyboard(window);
    // Push-to-talk is used with another window in front: say it there too.
    let mut toast = a.ptt.then(Toast::new);
    let mut _duck = None; // held for what its drop does
    let mut show = |line: String| {
        if let Some(toast) = toast.as_mut() {
            toast.line(&line);
        }
        output(if window { line } else { screen::style(&line, color) });
    };
    let speaker = a.speak.then(|| Speaker::new(playing));
    if a.speak && !a.barge_in && !a.ptt && a.mic_file.is_none() {
        show("🔇 Mic tạm tắt khi freefall đang đọc. Đeo tai nghe thì thêm --barge-in để chen ngang.".into());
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
        if a.ptt && TALK.listening.load(Ordering::SeqCst) != listening {
            listening = !listening;
            active = Instant::now();
            words.flush(&mut show);
            if listening {
                words.next_request();
            }
            show(if listening {
                "🎤 đang nghe…".into()
            } else {
                let ended = TALK.ended.lock().map(|e| e.clone()).unwrap_or_default();
                // Only a request cut off by the time limit needs its reason said.
                if ended.contains("quá lâu") {
                    "⏳ nghe quá lâu nên dừng, đang xử lý…".into()
                } else {
                    "⏳ đang xử lý…".into()
                }
            });
            if !listening {
                _duck = None; // the volume is back before the tone
            }
            if a.speak {
                beep(if listening { 880.0 } else { 520.0 });
            }
            if listening {
                _duck = Duck::start(); // the speakers would talk into the microphone
            }
        }
        match typed.try_recv() {
            // The window's talk button: the same as a tap on the shortcut.
            Ok(line) if window && a.ptt && line == "/talk" => {
                TALK.press();
                TALK.release();
            }
            Ok(line) => {
                if echo.is_own() {
                    show(format!("(bỏ qua chữ freefall tự gõ vào terminal: {line})"));
                    continue;
                }
                active = Instant::now();
                words.flush(&mut show);
                words.next_request();
                show(format!("⌨  bạn: {line}"));
                c.send_text(&line)?;
            }
            // Its window is gone: nothing may keep listening.
            Err(TryRecvError::Disconnected) if window => break "bạn tắt từ cửa sổ",
            Err(_) => {}
        }
        // A turn the model answers with no action never gets a final mark:
        // show what was heard once it stops growing.
        if heard.elapsed() >= Duration::from_millis(1500) {
            words.flush(&mut show);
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
                words.flush(&mut show);
                return Err(format!("live session ended: {}", s.error.unwrap_or_default()));
            }
            Some(BrainEvent::LiveTranscript(t)) => {
                active = Instant::now();
                heard = active;
                if t.role == "user" {
                    if !words.agent.is_empty() {
                        words.flush(&mut show);
                    }
                    words.user = t.text;
                } else {
                    words.agent = t.text;
                    if t.r#final {
                        words.flush(&mut show);
                    }
                }
            }
            Some(BrainEvent::LiveActivity { interrupted }) => {
                active = Instant::now();
                if let (true, Some(speaker)) = (interrupted, &speaker) {
                    speaker.stop();
                }
            }
            Some(BrainEvent::Say(s)) => show(format!("💬 {}", s.text)),
            Some(BrainEvent::TaskUpdated(t)) if t.state == "done" || t.state == "stopped" => {
                let state = if t.state == "done" { "xong" } else { "đã dừng" };
                show(format!("việc đã gõ: {state}"));
            }
            Some(BrainEvent::Error(e)) => show(format!("lỗi {}: {}", e.code, e.message)),
            Some(BrainEvent::Commands(batch)) => {
                active = Instant::now();
                words.flush(&mut show);
                for cmd in &batch.cmds {
                    if acts {
                        echo.posted(&cmd.line);
                    }
                    let result = c.results[shown..].iter().find(|r| r.cmd_id == cmd.cmd_id);
                    let what = screen::action(&cmd.line);
                    match result.and_then(|r| r.error.as_deref()) {
                        Some("stale_target") => show(format!("✗ {what} (màn hình vừa đổi)")),
                        Some(why) => show(format!("✗ {what} ({why})")),
                        None if acts => show(format!("✓ {what}")),
                        None => show(format!("○ {what} (chạy thử, không làm)")),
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
    words.flush(&mut show);
    c.close_dialog()?;
    c.stop_live()?;
    show(format!("dừng: {why}"));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_growing_reply_is_printed_once_and_a_repeated_one_again() {
        let mut words = Transcript::default();
        let mut lines = Vec::new();
        let mut say = |words: &mut Transcript, text: &str| {
            words.agent = text.into();
            words.flush(&mut |line| lines.push(line));
        };
        say(&mut words, "⚡ cuộn xuống ");
        say(&mut words, "⚡ cuộn xuống ");
        say(&mut words, "⚡ cuộn xuống ⚠ màn hình không đổi ");
        words.next_request();
        say(&mut words, "⚡ cuộn xuống ");
        assert_eq!(
            lines,
            [
                "🤖 freefall: ⚡ cuộn xuống",
                "🤖 freefall: ⚠ màn hình không đổi",
                "🤖 freefall: ⚡ cuộn xuống",
            ]
        );
    }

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

    fn open_ear(muted: Playing) -> Ear {
        Ear { muted, talk: None }
    }

    fn voice(level: i16) -> Vec<u8> {
        level.to_le_bytes().repeat(CHUNK / 2)
    }

    /// Feed (chunk, key down, presses); the number of chunks in each request.
    fn talk(steps: &[(Vec<u8>, bool, u64, usize)]) -> Vec<usize> {
        let mut t = Talk::default();
        let mut got = Vec::new();
        for (chunk, down, presses, times) in steps {
            for _ in 0..*times {
                got.extend(t.feed(chunk, *down, *presses).map(|said| said.len() / CHUNK));
            }
        }
        got
    }

    #[test]
    fn nothing_is_passed_on_until_the_key_is_pressed() {
        assert!(talk(&[(voice(9000), false, 0, 50)]).is_empty());
    }

    #[test]
    fn a_held_key_ends_the_request_on_release() {
        let steps = [
            (voice(10), false, 0, 5),
            (voice(9000), true, 1, 10),
            (voice(9000), false, 1, 1),
            (voice(9000), false, 1, 20),
        ];
        assert_eq!(talk(&steps), vec![12]); // one before the press, ten held, one more
    }

    #[test]
    fn it_says_how_the_request_ended() {
        let mut t = Talk::default();
        for _ in 0..9 {
            assert!(t.feed(&voice(9000), true, 1).is_none());
        }
        assert!(t.feed(&voice(9000), false, 1).is_some());
        assert_eq!(t.ended, "1.0s, bạn thả phím");
    }

    #[test]
    fn a_tap_ends_after_the_speaker_goes_quiet() {
        let steps = [
            (voice(10), false, 0, 5),
            (voice(10), true, 1, 1),
            (voice(9000), false, 1, 8),
            (voice(10), false, 1, 30),
        ];
        assert_eq!(talk(&steps), vec![1 + 1 + 8 + TAP_QUIET as usize]);
    }

    #[test]
    fn a_release_that_never_arrives_still_ends() {
        let steps = [
            (voice(10), false, 0, 5),
            (voice(9000), true, 1, 8),
            (voice(10), true, 1, 60),
        ];
        assert_eq!(talk(&steps), vec![1 + 8 + HELD_QUIET as usize]);
    }

    #[test]
    fn a_second_press_ends_it_and_the_next_one_starts_anew() {
        let steps = [
            (voice(10), false, 0, 5),
            (voice(9000), false, 1, 7),
            (voice(9000), false, 2, 1),
            (voice(9000), false, 2, 9),
            (voice(9000), false, 3, 7),
            (voice(9000), false, 4, 1),
        ];
        assert_eq!(talk(&steps).len(), 2);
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
        pump_audio(audio.as_slice(), tx, SKIP, open_ear(Playing::default()));
        assert_eq!(rx.iter().collect::<Vec<_>>(), vec![vec![1u8; CHUNK]]);
    }

    #[test]
    fn the_microphone_is_deaf_while_the_reply_plays() {
        let playing = Playing::default();
        queue_playing(&playing, RATE * 2 * 5); // five seconds of audio
        let (tx, rx) = sync_channel(10);
        pump_audio(vec![1u8; CHUNK * 3].as_slice(), tx, 0, open_ear(playing.clone()));
        assert_eq!(rx.iter().count(), 0);

        *playing.lock().unwrap() = Some(Instant::now() - TAIL * 2); // finished
        let (tx, rx) = sync_channel(10);
        pump_audio(vec![1u8; CHUNK * 3].as_slice(), tx, 0, open_ear(playing));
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
