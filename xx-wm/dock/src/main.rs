// SPDX-License-Identifier: MPL-2.0
//! `xx-dock`: the command line. See `README.md` for the interfaces.
#![forbid(unsafe_code)]
#![deny(
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::panic,
    clippy::indexing_slicing
)]

use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::mpsc;
use std::time::{Duration, Instant};

use xx_dock::config::{config_home, config_path, Config};
use xx_dock::control;
use xx_dock::daemon::{Daemon, Msg, RealSystem};
use xx_dock::files::{ensure_dir, parse_mode_file, RealFiles};
use xx_dock::hypr;
use xx_dock::{inputs, log, uevent, Mode};

const USAGE: &str = "\
usage: xx-dock [--config PATH] [COMMAND]

commands:
  run        run the daemon (the default)
  once       reconcile once and exit (refused while the daemon runs)
  mode       print the current mode: handset, keyboard or desk
  status     print the daemon's status document (JSON)
  reconcile  ask the daemon to reconcile now
  keyboards  list input devices and whether each counts as a keyboard
  config     print the effective config

environment:
  XX_DOCK_CONFIG   config file (default $XDG_CONFIG_HOME/xx-dock/config.toml)
  XX_DOCK_DEBUG=1  debug logging
  XX_OS_HYPR_DIR   profile root, when the config does not set one
";

struct Env {
    runtime: PathBuf,
    config_home: PathBuf,
    cfg: Config,
}

fn env_var(name: &str) -> Option<String> {
    std::env::var(name).ok().filter(|v| !v.is_empty())
}

fn load_env(config_arg: Option<&Path>) -> Result<Env, String> {
    let runtime = env_var("XDG_RUNTIME_DIR")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .ok_or("XDG_RUNTIME_DIR is not set to an absolute path")?;
    let config_home = config_home(&env_var)
        .ok_or("neither XDG_CONFIG_HOME nor HOME is set to an absolute path")?;
    let (mut cfg, warnings) = match config_path(config_arg, &env_var) {
        Some(p) => Config::load(&p),
        None => (Config::default(), Vec::new()),
    };
    for w in warnings {
        xx_dock::warn!("config: {w}");
    }
    // The session exports the profile root; the config file wins if it
    // names one.
    if cfg.profiles_root == Config::default().profiles_root {
        if let Some(dir) = env_var("XX_OS_HYPR_DIR")
            .map(PathBuf::from)
            .filter(|p| p.is_absolute())
        {
            cfg.profiles_root = dir;
        }
    }
    Ok(Env {
        runtime,
        config_home,
        cfg,
    })
}

fn control_path(env: &Env) -> PathBuf {
    RealFiles::new(&env.config_home, &env.runtime).control_path()
}

fn run_daemon(env: Env) -> Result<(), String> {
    let files = RealFiles::new(&env.config_home, &env.runtime);
    ensure_dir(&files.state_dir, true)
        .map_err(|e| format!("{}: {e}", files.state_dir.display()))?;
    let listener = control::bind(&files.control_path()).map_err(|e| e.to_string())?;
    let preferred = env_var("HYPRLAND_INSTANCE_SIGNATURE");
    let (tx, rx) = mpsc::channel();
    control::spawn_server(listener, tx.clone(), Msg::control)
        .map_err(|e| format!("control thread: {e}"))?;
    hypr::spawn_listener(
        env.runtime.clone(),
        preferred.clone(),
        tx.clone(),
        Msg::hypr,
    )
    .map_err(|e| format!("event thread: {e}"))?;
    if env.cfg.watch_udev {
        // Without uevents the daemon still works, on Hyprland events and
        // the periodic resync; keyboards are then picked up late.
        if let Err(e) = uevent::spawn_listener(tx.clone(), Msg::uevent) {
            xx_dock::warn!("no uevents ({e}); keyboards are noticed at the next resync");
        }
    }
    drop(tx);
    xx_dock::info!(
        "started; profiles under {}, debounce {} ms",
        env.cfg.profiles_root.display(),
        env.cfg.debounce.as_millis()
    );
    let sys = RealSystem::new(&env.cfg, env.runtime.clone(), &env.config_home, preferred);
    let mut daemon = Daemon::new(sys, env.cfg);
    daemon.run(&rx).map_err(|e| e.to_string())
}

fn once(env: Env) -> Result<(), String> {
    let path = control_path(&env);
    if control::request(&path, "mode", Duration::from_secs(2)).is_ok() {
        return Err("the daemon is running; use `xx-dock reconcile`".into());
    }
    let sys = RealSystem::new(
        &env.cfg,
        env.runtime.clone(),
        &env.config_home,
        env_var("HYPRLAND_INSTANCE_SIGNATURE"),
    );
    let mut daemon = Daemon::new(sys, env.cfg);
    let mode = daemon.reconcile_now(Instant::now())?;
    println!("{mode}");
    Ok(())
}

fn ask(env: &Env, req: &str) -> Result<String, String> {
    let path = control_path(env);
    control::request(&path, req, control::REPLY_TIMEOUT)
        .map_err(|e| format!("no daemon at {}: {e}", path.display()))
}

fn mode(env: &Env) -> Result<(), String> {
    if let Ok(reply) = ask(env, "mode") {
        println!("{reply}");
        return Ok(());
    }
    // No daemon: the mode file is what the session reads anyway.
    let files = RealFiles::new(&env.config_home, &env.runtime);
    let mode = match std::fs::read_to_string(files.mode_path()) {
        Ok(text) => parse_mode_file(&text),
        Err(_) => Mode::Handset,
    };
    println!("{mode}");
    Ok(())
}

fn status(env: &Env) -> Result<(), String> {
    match ask(env, "status") {
        Ok(reply) => {
            println!("{reply}");
            Ok(())
        }
        Err(e) => {
            let files = RealFiles::new(&env.config_home, &env.runtime);
            let text = std::fs::read_to_string(files.status_path()).map_err(|_| e)?;
            print!("{text}");
            Ok(())
        }
    }
}

fn reconcile(env: &Env) -> Result<(), String> {
    let reply = ask(env, "reconcile")?;
    println!("{reply}");
    if reply.starts_with("ok") {
        Ok(())
    } else {
        Err("reconcile failed".into())
    }
}

fn keyboards(env: &Env) -> Result<(), String> {
    let devices = inputs::scan(
        &env.cfg.sysfs,
        &env.cfg.udev_data,
        &env.cfg.keyboard_ignore_list(),
    )
    .map_err(|e| format!("{}: {e}", env.cfg.sysfs.display()))?;
    for d in devices {
        println!(
            "{:<10} {:<13} {}",
            d.sysname,
            d.verdict.as_str(),
            xx_dock::keyboard::name(&d.props)
        );
    }
    Ok(())
}

fn main() -> ExitCode {
    let debug = env_var("XX_DOCK_DEBUG").is_some_and(|v| v != "0");
    log::set_debug(debug);
    // The `<N>` priority prefix only under systemd.
    log::set_prefix(env_var("JOURNAL_STREAM").is_some() || env_var("INVOCATION_ID").is_some());

    let mut args = std::env::args_os().skip(1);
    let mut config_arg: Option<PathBuf> = None;
    let mut command: Option<String> = None;
    while let Some(arg) = args.next() {
        let Some(arg) = arg.to_str().map(str::to_owned) else {
            eprintln!("xx-dock: argument is not UTF-8\n{USAGE}");
            return ExitCode::from(2);
        };
        match arg.as_str() {
            "-h" | "--help" => {
                print!("{USAGE}");
                return ExitCode::SUCCESS;
            }
            "-V" | "--version" => {
                println!("xx-dock {}", env!("CARGO_PKG_VERSION"));
                return ExitCode::SUCCESS;
            }
            "--config" => match args.next() {
                Some(p) => config_arg = Some(PathBuf::from(p)),
                None => {
                    eprintln!("xx-dock: --config needs a path\n{USAGE}");
                    return ExitCode::from(2);
                }
            },
            _ if command.is_none() && !arg.starts_with('-') => command = Some(arg),
            _ => {
                eprintln!("xx-dock: unexpected argument {arg:?}\n{USAGE}");
                return ExitCode::from(2);
            }
        }
    }

    let env = match load_env(config_arg.as_deref()) {
        Ok(e) => e,
        Err(e) => {
            xx_dock::error!("{e}");
            return ExitCode::FAILURE;
        }
    };
    let result = match command.as_deref().unwrap_or("run") {
        "run" => run_daemon(env),
        "once" => once(env),
        "mode" => mode(&env),
        "status" => status(&env),
        "reconcile" => reconcile(&env),
        "keyboards" => keyboards(&env),
        "config" => {
            print!("{}", env.cfg.to_toml());
            Ok(())
        }
        other => {
            eprintln!("xx-dock: unknown command {other:?}\n{USAGE}");
            return ExitCode::from(2);
        }
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            xx_dock::error!("{e}");
            ExitCode::FAILURE
        }
    }
}
