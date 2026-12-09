// SPDX-License-Identifier: MPL-2.0
fn main() {
    let args: Vec<std::ffi::OsString> = std::env::args_os().skip(1).collect();
    std::process::exit(xx_keyring::cli::run(&args, std::io::stdin().lock()));
}
