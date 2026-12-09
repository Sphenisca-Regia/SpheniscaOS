// SPDX-License-Identifier: MPL-2.0
//! `xx-hypr-ipc`: XX-WM's helper for Hyprland. See `usage()`. Output goes
//! through `writeln!`, not `println!`, so a closed pipe is an error, not a
//! panic.

#![forbid(unsafe_code)]
#![deny(
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::panic,
    clippy::indexing_slicing
)]

use std::io::{self, BufWriter, Write};
use std::process::ExitCode;

use hypr_ipc::control::{self, Power};
use hypr_ipc::model::{Address, Window};
use hypr_ipc::{events, mode, shell, Error, Instance};
use serde_json::{json, Value};

fn usage() -> &'static str {
    "usage: xx-hypr-ipc COMMAND
  shell                 JSON lines: state out on stdout, requests in on stdin
  events                Hyprland's events as JSON lines
  windows               the window list as JSON
  activate ADDRESS      focus a window (and its workspace)
  close ADDRESS         ask a window to close
  workspace N           switch to workspace N
  dpms on|off|toggle [MONITOR]
                        screen power, of one monitor or all
  locked                true or false
  mode                  the xx-dock mode: handset, keyboard or desk

The Hyprland instance is $XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE
(or $XX_HYPR_SOCKET_DIR). Exit status: 0 done, 1 failed, 2 usage."
}

enum Failure {
    Usage(String),
    Failed(Error),
}

impl From<Error> for Failure {
    fn from(err: Error) -> Self {
        Failure::Failed(err)
    }
}

impl From<io::Error> for Failure {
    fn from(err: io::Error) -> Self {
        Failure::Failed(Error::Io(err))
    }
}

fn address(arg: Option<&String>) -> Result<Address, Failure> {
    let arg = arg.ok_or_else(|| Failure::Usage("missing window address".into()))?;
    Address::parse(arg).ok_or_else(|| Failure::Usage(format!("not a window address: {arg}")))
}

fn print_line(out: &mut impl Write, value: &Value) -> Result<(), Failure> {
    let text = serde_json::to_string(value).map_err(|e| Error::BadArgument(e.to_string()))?;
    writeln!(out, "{text}")?;
    out.flush()?;
    Ok(())
}

fn run(args: &[String]) -> Result<(), Failure> {
    let command = args.first().map(String::as_str).unwrap_or_default();
    let rest = args.get(1..).unwrap_or_default();
    if command.is_empty() {
        return Err(Failure::Usage("no command".into()));
    }
    if matches!(command, "-h" | "--help" | "help") {
        writeln!(io::stdout().lock(), "{}", usage())?;
        return Ok(());
    }
    if command == "mode" {
        writeln!(io::stdout().lock(), "{}", mode::read())?;
        return Ok(());
    }
    let inst = Instance::from_env()?;
    let stdout = io::stdout();
    match command {
        "shell" => {
            let input = io::BufReader::new(io::stdin());
            let output = BufWriter::new(stdout.lock());
            shell::run(inst, input, output, shell::Options::default())?;
        }
        "events" => {
            let mut out = BufWriter::new(stdout.lock());
            for item in events::connect(&inst, None)? {
                let event = item?;
                print_line(
                    &mut out,
                    &json!({ "event": event.name, "data": event.data }),
                )?;
            }
            return Err(Failure::Failed(Error::Hyprland(
                "the event stream ended".into(),
            )));
        }
        "windows" => {
            let list: Vec<Value> = control::windows(&inst)?
                .iter()
                .map(Window::to_json)
                .collect();
            print_line(&mut stdout.lock(), &Value::Array(list))?;
        }
        "activate" => control::activate(&inst, address(rest.first())?)?,
        "close" => control::close(&inst, address(rest.first())?)?,
        "workspace" => {
            let n = rest
                .first()
                .and_then(|n| n.parse::<i64>().ok())
                .ok_or_else(|| Failure::Usage("workspace needs a number".into()))?;
            control::workspace(&inst, n)?;
        }
        "dpms" => {
            let power = rest
                .first()
                .and_then(|p| Power::parse(p))
                .ok_or_else(|| Failure::Usage("dpms needs on, off or toggle".into()))?;
            control::set_power(&inst, power, rest.get(1).map(String::as_str))?;
        }
        "locked" => writeln!(stdout.lock(), "{}", control::locked(&inst)?)?,
        other => return Err(Failure::Usage(format!("unknown command {other:?}"))),
    }
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(Failure::Usage(why)) => {
            let _ = writeln!(io::stderr(), "xx-hypr-ipc: {why}\n{}", usage());
            ExitCode::from(2)
        }
        Err(Failure::Failed(err)) => {
            let _ = writeln!(io::stderr(), "xx-hypr-ipc: {err}");
            ExitCode::FAILURE
        }
    }
}
