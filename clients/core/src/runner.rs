//! The command line both client binaries share.
//!
//! ```text
//! freefall-windows --fake [--brain ws://127.0.0.1:8765/v1/session] [--text "..."]
//!                  [--mode dry-run|background|drive] [--private NAME] [--seconds N]
//! ```
//!
//! Dry-run is the default. `--fake` uses the fake backends (fixture frame,
//! scripted accessibility tree, input recorder): nothing on this machine is
//! captured or touched. Without `--fake` the OS backends are used once they
//! exist. A headless client denies every confirmation.

use std::time::{Duration, Instant};

use crate::backend::Backends;
use crate::fakes;
use crate::privacy::{CaptureScope, TargetBinding};
use crate::protocol::{BrainEvent, DEFAULT_BRAIN_URL, Mode};
use crate::safety::ConfirmPolicy;
use crate::session::{Client, ClientConfig, UserMonitor};
use crate::transport::{Transport, WsTransport};

#[derive(Debug, Clone, PartialEq)]
pub struct Args {
    pub brain: String,
    pub text: Option<String>,
    pub mode: Mode,
    pub private: Option<String>,
    pub fake: bool,
    pub seconds: u64,
    /// Explicit consent to post real input in drive mode (`--drive-consent`).
    pub drive_consent: bool,
    /// Approve the brain's confirmation prompts instead of denying them.
    pub confirm: bool,
    /// Ask y/N on the terminal for each confirmation prompt.
    pub ask_confirm: bool,
    /// Ask in a desktop dialog for each confirmation prompt.
    pub dialog_confirm: bool,
    /// Live mode: stream microphone and screen until stopped.
    pub live: bool,
    /// Live mode ends after this many seconds with nothing said or done (0: never).
    pub idle: u64,
    /// Live model, `vendor:model`; the brain's configured one by default.
    pub live_provider: Option<String>,
    /// Play a WAV (PCM16 24 kHz mono) instead of the microphone (tests).
    pub mic_file: Option<String>,
    /// Play the live model's voice.
    pub speak: bool,
    /// Live mode: keep the microphone open while the reply plays (headphones).
    pub barge_in: bool,
    /// Live mode: send only what is said while the talk shortcut is on.
    pub ptt: bool,
}

const LIVE_SECONDS: u64 = 900;
const LIVE_IDLE: u64 = 120;

pub fn parse_args(args: &[String]) -> Result<Args, String> {
    let mut a = Args {
        brain: DEFAULT_BRAIN_URL.into(),
        text: None,
        mode: Mode::DryRun,
        private: None,
        fake: false,
        seconds: 30,
        drive_consent: false,
        confirm: false,
        ask_confirm: false,
        dialog_confirm: false,
        live: false,
        idle: LIVE_IDLE,
        live_provider: None,
        mic_file: None,
        speak: true,
        barge_in: false,
        ptt: false,
    };
    let mut seconds_given = false;
    let mut it = args.iter();
    while let Some(flag) = it.next() {
        let mut value = || it.next().cloned().ok_or(format!("{flag} needs a value"));
        match flag.as_str() {
            "--brain" => a.brain = value()?,
            "--text" => a.text = Some(value()?),
            "--mode" => a.mode = Mode::parse(&value()?).ok_or("mode is dry-run, background, guide or drive")?,
            "--private" => a.private = Some(value()?),
            "--seconds" => {
                a.seconds = value()?.parse().map_err(|_| "seconds must be a number")?;
                seconds_given = true;
            }
            "--live" => a.live = true,
            "--idle" => a.idle = value()?.parse().map_err(|_| "idle must be a number")?,
            "--live-provider" => a.live_provider = Some(value()?),
            "--mic-file" => a.mic_file = Some(value()?),
            "--no-speak" => a.speak = false,
            "--barge-in" => a.barge_in = true,
            "--ptt" => (a.ptt, a.live) = (true, true),
            "--dialog-confirm" => a.dialog_confirm = true,
            "--fake" => a.fake = true,
            "--drive-consent" => a.drive_consent = true,
            "--confirm" => a.confirm = true,
            "--ask-confirm" => a.ask_confirm = true,
            "--help" | "-h" => return Err(USAGE.into()),
            other => return Err(format!("unknown argument {other}\n{USAGE}")),
        }
    }
    // Drive posts real input. It stays refused unless the user passes
    // --drive-consent on the command line, which is the app consent flow for
    // this headless client; confirmations are still denied unless --confirm.
    if a.mode == Mode::Drive && !a.drive_consent {
        return Err(
            "drive mode needs explicit consent: run with --mode drive --drive-consent (add --confirm to approve the \
             brain's confirmation prompts)"
                .into(),
        );
    }
    if a.text.as_ref().is_some_and(|text| text.trim().is_empty()) {
        return Err("--text needs a non-empty request".into());
    }
    if a.live {
        if a.text.is_some() {
            return Err("--live listens to the microphone: leave out --text".into());
        }
        if !seconds_given {
            a.seconds = LIVE_SECONDS;
        }
    }
    Ok(a)
}

pub const USAGE: &str = "usage: --fake [--brain URL] [--text TEXT] [--mode dry-run|background|guide|drive] [--private NAME] [--seconds N] [--drive-consent] [--confirm|--ask-confirm|--dialog-confirm] [--live [--idle N] [--live-provider SPEC] [--mic-file WAV] [--barge-in]] [--ptt]";

/// The fake app instance `--private` binds to in fake runs.
pub const FAKE_TARGET: TargetBinding = TargetBinding {
    pid: 4242,
    start_time: 1,
};
const TASK_TIMEOUT: &str = "timed out before the task ended";

/// The binaries' exit code for a run: 0 when the task finished (or there was
/// no task, only a connection check), 1 with the reason on stderr otherwise.
/// Lines already went to stdout, so a failed task still shows its results.
pub fn exit_code(result: Result<(), String>) -> i32 {
    match result {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("error: {e}");
            1
        }
    }
}

pub fn main(client_name: &str, real: fn() -> Result<Backends, String>) -> i32 {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let a = match parse_args(&args) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            return 2;
        }
    };
    let backends = if a.fake {
        fakes::backends(a.private.as_ref().map(|_| FAKE_TARGET)).0
    } else {
        match real() {
            Ok(b) => b,
            Err(e) => {
                eprintln!("{e}");
                return 2;
            }
        }
    };
    exit_code(run_with_output(client_name, &a, backends, RunHooks::fake(), |line| {
        println!("{line}")
    }))
}

/// What an OS binary adds to [`run`]: the real Private-mode target and the
/// user-input monitor (low-level hooks on Windows).
pub struct RunHooks {
    /// The app instance `--private NAME` binds to.
    pub target: TargetBinding,
    /// User input from the OS monitor. The session owns it and polls it
    /// between brain messages and before every command (Esc twice stops
    /// everything, other input takes over).
    pub user_events: UserMonitor,
}

impl RunHooks {
    /// The hooks of a `--fake` run: the fake target and no user input.
    pub fn fake() -> Self {
        RunHooks {
            target: FAKE_TARGET,
            user_events: Box::new(Vec::new),
        }
    }
}

/// Connect, send one request, answer the brain until the task ends or time is up.
/// A timeout or a task the brain stopped is an error; its lines are dropped
/// (the binaries use [`run_with_output`], which prints them first).
pub fn run(client_name: &str, a: &Args, backends: Backends) -> Result<Vec<String>, String> {
    run_with(client_name, a, backends, RunHooks::fake())
}

/// [`run`] with a real target and a user-input monitor.
pub fn run_with(client_name: &str, a: &Args, backends: Backends, hooks: RunHooks) -> Result<Vec<String>, String> {
    let mut lines = Vec::new();
    run_with_output(client_name, a, backends, hooks, |line| lines.push(line))?;
    Ok(lines)
}

/// [`run_with`] that hands each line to `output` as it comes, so command
/// results and replies stay visible even when the task fails.
pub fn run_with_output(
    client_name: &str,
    a: &Args,
    backends: Backends,
    hooks: RunHooks,
    mut output: impl FnMut(String),
) -> Result<(), String> {
    // Don't submit a task the client would abandon at once.
    if a.text.is_some() && a.seconds == 0 {
        return Err(TASK_TIMEOUT.into());
    }
    let mut cfg = ClientConfig::new(client_name);
    cfg.mode = a.mode;
    cfg.drive_consent = a.drive_consent;
    if a.dialog_confirm {
        cfg.confirm = ConfirmPolicy::Dialog;
    } else if a.ask_confirm {
        cfg.confirm = ConfirmPolicy::Ask;
    } else if a.confirm {
        cfg.confirm = ConfirmPolicy::Approve;
    }
    if let Some(name) = &a.private {
        cfg.scope = CaptureScope::Private {
            display: 1,
            binding: hooks.target,
            name: name.clone(),
        };
    }
    let t = WsTransport::connect(&a.brain, Duration::from_secs(5))?;
    let mut c = Client::new(cfg, t, backends);
    c.set_user_monitor(hooks.user_events);
    let created = c.start(Duration::from_secs(5))?;
    if !a.live {
        output(format!("session {} with {}", created.session, created.brain));
    }
    c.capture_once()?;
    if a.live {
        let outcome = crate::live::run(&mut c, a, &mut output);
        c.release_input();
        return outcome;
    }
    let outcome = match &a.text {
        None => Ok(()), // a connection check
        Some(text) => {
            c.send_text(text)?;
            let start = Instant::now();
            wait_for_task(&mut c, Duration::from_secs(a.seconds), || start.elapsed())
        }
    };
    // Exit: let go of anything the agent still holds (the Drop does it too,
    // for error paths; this one reports what was released).
    let released = c.release_input();
    for r in &c.results {
        output(format!(
            "{} ok={} {}",
            r.cmd_id,
            r.ok,
            r.error.as_deref().unwrap_or_default()
        ));
    }
    for s in &c.said {
        output(format!("say: {s}"));
    }
    if c.stopped() {
        output("stopped: Esc pressed twice".into());
    }
    if !released.is_empty() {
        output(format!("released: {}", released.join(", ")));
    }
    outcome
}

/// Answer the brain until the task ends. `Ok` when it is done or the user
/// pressed Esc twice (their own stop, reported as a line); an error when the
/// brain stopped it or `budget` ran out. Polls take the remaining budget, so a
/// huge `--seconds` never overflows an `Instant`.
fn wait_for_task<T: Transport>(
    c: &mut Client<T>,
    budget: Duration,
    mut elapsed: impl FnMut() -> Duration,
) -> Result<(), String> {
    let mut last_frame = Duration::ZERO;
    loop {
        let remaining = budget.saturating_sub(elapsed());
        if remaining.is_zero() {
            break;
        }
        c.poll_user()?;
        if c.stopped() {
            return Ok(());
        }
        let event = c.pump(remaining.min(Duration::from_millis(100)))?;
        if c.stopped() {
            return Ok(()); // Esc twice while a batch ran
        }
        if let Some(BrainEvent::TaskUpdated(t)) = event {
            match t.state.as_str() {
                "done" => return Ok(()),
                "stopped" => return Err("task stopped".into()),
                _ => {}
            }
        }
        // A read can cross both the refresh interval and the task timeout.
        let now = elapsed();
        if now >= budget {
            break;
        }
        if now.saturating_sub(last_frame) >= Duration::from_secs(1) {
            c.capture_once()?;
            last_frame = elapsed();
        }
    }
    Err(TASK_TIMEOUT.into())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(v: &[&str]) -> Vec<String> {
        v.iter().map(|x| x.to_string()).collect()
    }

    #[test]
    fn refresh_only_while_the_task_is_pending() {
        use crate::protocol::{encode, ev};
        use crate::transport::mem_pair;
        use serde_json::json;

        let check = |states: &[&str], seconds, expected, frames| {
            let (transport, mut brain) = mem_pair();
            let (backends, h) = fakes::backends(Some(FAKE_TARGET));
            let mut cfg = ClientConfig::new("test");
            cfg.scope = CaptureScope::Private {
                display: 1,
                binding: FAKE_TARGET,
                name: "Fixture".into(),
            };
            let mut c = Client::new(cfg, transport, backends);
            let created = json!({"session": "s_1", "brain": "test"});
            brain
                .send_text(encode(ev::SESSION_CREATED, Some("s_1"), 0.0, 1, &created))
                .unwrap();
            c.start(Duration::from_secs(1)).unwrap();
            c.capture_once().unwrap();
            for (i, state) in states.iter().enumerate() {
                let task = json!({"task_id": 1, "state": state, "title": "test"});
                brain
                    .send_text(encode(ev::TASK_UPDATED, Some("s_1"), 1.0, i as u64 + 2, &task))
                    .unwrap();
            }
            // The first read reaches the one-second refresh boundary.
            let budget = Duration::from_secs(seconds);
            let mut clock = [0, 1, 1, 1].into_iter().map(Duration::from_secs);
            let outcome = wait_for_task(&mut c, budget, || clock.next().unwrap_or(budget));
            assert_eq!(outcome, expected);
            assert_eq!(*h.grabs.borrow(), frames);
            assert_eq!(h.ax_reads.borrow().len(), frames as usize);
        };
        check(&["done"], u64::MAX, Ok(()), 1);
        check(&["stopped"], 2, Err("task stopped".into()), 1);
        check(&["active"], 1, Err(TASK_TIMEOUT.into()), 1);
        check(&["active", "done"], 2, Ok(()), 2);
    }

    #[test]
    fn dry_run_is_the_default_and_drive_is_refused() {
        let a = parse_args(&s(&["--fake", "--text", "hi"])).unwrap();
        assert_eq!(
            (a.mode, a.fake, a.brain.as_str()),
            (Mode::DryRun, true, DEFAULT_BRAIN_URL)
        );
        assert!(parse_args(&s(&["--text", "  "])).is_err());
        assert!(parse_args(&s(&["--mode", "drive"])).is_err());
        let consented = parse_args(&s(&["--mode", "drive", "--drive-consent", "--confirm"])).unwrap();
        assert_eq!(
            (consented.mode, consented.drive_consent, consented.confirm),
            (Mode::Drive, true, true)
        );
        let asking = parse_args(&s(&["--mode", "drive", "--drive-consent", "--ask-confirm"])).unwrap();
        assert!(asking.ask_confirm && !asking.confirm);
        assert!(
            parse_args(&s(&["--mode", "dry-run", "--drive-consent"]))
                .unwrap()
                .drive_consent
        );
        assert!(parse_args(&s(&["--mode"])).is_err());
        assert!(parse_args(&s(&["--bogus"])).is_err());
        assert_eq!(
            parse_args(&s(&["--mode", "background", "--private", "FixtureApp"]))
                .unwrap()
                .private
                .as_deref(),
            Some("FixtureApp")
        );
    }
}
