// SPDX-License-Identifier: MPL-2.0
//! Reading the input devices connected now, from sysfs and the udev
//! database. Nothing here depends on event history.
//!
//! For each `/sys/class/input/inputN`:
//!
//! * the kernel's `uevent` file gives `PRODUCT`, `NAME`, `KEY`, ...;
//! * the canonical path of the directory gives `DEVPATH`;
//! * udev's database adds `ID_INPUT_KEYBOARD` and friends: `+input:inputN`
//!   for the device and `c13:M` for each `eventK` node under it (udev names
//!   files for devices without a device number `+<subsystem>:<sysname>` and
//!   character devices `c<major>:<minor>`).
use std::fs;
use std::io::Read;
use std::path::Path;

use crate::keyboard::{self, Props, Verdict};

/// The largest property file read.
const MAX_FILE: u64 = 256 << 10;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Device {
    /// `inputN`.
    pub sysname: String,
    pub props: Props,
    pub verdict: Verdict,
}

impl Device {
    /// `Name (inputN)` for logs and status.
    pub fn label(&self) -> String {
        let name = keyboard::name(&self.props);
        if name.is_empty() {
            self.sysname.clone()
        } else {
            format!("{name} ({})", self.sysname)
        }
    }
}

fn read_small(path: &Path) -> Option<String> {
    let file = fs::File::open(path).ok()?;
    let mut bytes = Vec::new();
    file.take(MAX_FILE).read_to_end(&mut bytes).ok()?;
    Some(String::from_utf8_lossy(&bytes).into_owned())
}

/// `KEY=VALUE` lines (kernel uevent format). Lines without `=` are skipped.
pub fn parse_uevent(text: &str) -> Props {
    text.lines()
        .filter_map(|l| l.split_once('='))
        .filter(|(k, _)| !k.is_empty())
        .map(|(k, v)| (k.to_owned(), v.to_owned()))
        .collect()
}

/// The `E:KEY=VALUE` lines of a udev database file.
pub fn parse_udev_db(text: &str) -> Props {
    text.lines()
        .filter_map(|l| l.strip_prefix("E:"))
        .filter_map(|l| l.split_once('='))
        .filter(|(k, _)| !k.is_empty())
        .map(|(k, v)| (k.to_owned(), v.to_owned()))
        .collect()
}

fn is_input_sysname(name: &str) -> bool {
    name.strip_prefix("input")
        .is_some_and(|n| !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()))
}

fn is_event_sysname(name: &str) -> bool {
    name.strip_prefix("event")
        .is_some_and(|n| !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()))
}

/// `major:minor` as written in a sysfs `dev` file.
fn dev_number(text: &str) -> Option<(u32, u32)> {
    let (a, b) = text.trim().split_once(':')?;
    Some((a.parse().ok()?, b.parse().ok()?))
}

fn merge(into: &mut Props, from: Props) {
    for (k, v) in from {
        into.entry(k).or_insert(v);
    }
}

/// Reads one `inputN` device. `None` when it vanished while being read.
pub fn read_device(
    sysfs: &Path,
    udev_data: &Path,
    sysname: &str,
    ignored: &[String],
) -> Option<Device> {
    let dir = sysfs.join("class/input").join(sysname);
    let mut props = parse_uevent(&read_small(&dir.join("uevent"))?);
    if let (Ok(real), Ok(root)) = (fs::canonicalize(&dir), fs::canonicalize(sysfs)) {
        if let Ok(rel) = real.strip_prefix(&root) {
            props.insert("DEVPATH".into(), format!("/{}", rel.display()));
        }
    }
    if let Some(text) = read_small(&udev_data.join(format!("+input:{sysname}"))) {
        merge(&mut props, parse_udev_db(&text));
    }
    if let Ok(children) = fs::read_dir(&dir) {
        for child in children.flatten() {
            let name = child.file_name();
            if !name.to_str().is_some_and(is_event_sysname) {
                continue;
            }
            let Some((major, minor)) =
                read_small(&child.path().join("dev")).and_then(|t| dev_number(&t))
            else {
                continue;
            };
            if let Some(text) = read_small(&udev_data.join(format!("c{major}:{minor}"))) {
                merge(&mut props, parse_udev_db(&text));
            }
        }
    }
    let verdict = keyboard::classify(&props, ignored);
    Some(Device {
        sysname: sysname.to_owned(),
        props,
        verdict,
    })
}

/// Every input device present now, sorted by sysname. A missing
/// `class/input` directory means no devices.
pub fn scan(sysfs: &Path, udev_data: &Path, ignored: &[String]) -> std::io::Result<Vec<Device>> {
    let class = sysfs.join("class/input");
    let entries = match fs::read_dir(&class) {
        Ok(e) => e,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(e),
    };
    let mut names: Vec<String> = entries
        .flatten()
        .filter_map(|e| e.file_name().into_string().ok())
        .filter(|n| is_input_sysname(n))
        .collect();
    names.sort_by_key(|n| (n.len(), n.clone()));
    Ok(names
        .iter()
        .filter_map(|n| read_device(sysfs, udev_data, n, ignored))
        .collect())
}

/// The qualifying keyboards, as labels.
pub fn keyboards(
    sysfs: &Path,
    udev_data: &Path,
    ignored: &[String],
) -> std::io::Result<Vec<String>> {
    Ok(scan(sysfs, udev_data, ignored)?
        .iter()
        .filter(|d| d.verdict == Verdict::Keyboard)
        .map(Device::label)
        .collect())
}

/// Test and integration-test helper: lays out a fake `inputN` device the way
/// sysfs and udev do (a real directory under `devices/`, a symlink in
/// `class/input`, an `eventK` child with a `dev` file and udev db files).
pub mod fake {
    use std::fs;
    use std::io;
    use std::path::Path;

    pub struct FakeInput<'a> {
        pub n: u32,
        /// Path under the fake sysfs `devices/`, ending in `input/inputN`.
        pub devpath: String,
        pub uevent: &'a str,
        /// udev `E:` properties written to `c13:<64+n>`.
        pub udev: &'a [(&'a str, &'a str)],
    }

    pub fn add(sysfs: &Path, udev_data: &Path, dev: &FakeInput<'_>) -> io::Result<()> {
        let rel = dev.devpath.trim_start_matches('/');
        let real = sysfs.join(rel);
        let event = real.join(format!("event{}", dev.n));
        fs::create_dir_all(&event)?;
        fs::write(real.join("uevent"), dev.uevent)?;
        let minor = 64 + dev.n;
        fs::write(event.join("dev"), format!("13:{minor}\n"))?;
        let class = sysfs.join("class/input");
        fs::create_dir_all(&class)?;
        let link = class.join(format!("input{}", dev.n));
        let _ = fs::remove_file(&link);
        std::os::unix::fs::symlink(&real, &link)?;
        fs::create_dir_all(udev_data)?;
        let mut db = String::new();
        for (k, v) in dev.udev {
            db.push_str(&format!("E:{k}={v}\n"));
        }
        fs::write(udev_data.join(format!("c13:{minor}")), db)?;
        Ok(())
    }

    pub fn remove(sysfs: &Path, udev_data: &Path, n: u32) -> io::Result<()> {
        let link = sysfs.join(format!("class/input/input{n}"));
        if let Ok(real) = fs::canonicalize(&link) {
            fs::remove_file(&link)?;
            fs::remove_dir_all(real)?;
        }
        let _ = fs::remove_file(udev_data.join(format!("c13:{}", 64 + n)));
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::fake::{add, remove, FakeInput};
    use super::*;
    use std::path::PathBuf;

    const FULL_KB: &str = "1000000000007 ff800000000007ff febeffdff3cfffff fffffffffffffffe";

    fn tempdir(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("xx-dock-inputs-{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn parsers() {
        let p = parse_uevent("PRODUCT=3/1/2/3\nNAME=\"A=B\"\njunk\n=x\n");
        assert_eq!(p.get("NAME").unwrap(), "\"A=B\"");
        assert_eq!(p.len(), 2);
        let u = parse_udev_db(
            "S:input/by-id/x\nE:ID_INPUT=1\nE:ID_INPUT_KEYBOARD=1\nG:seat\nE:\nI:123\n",
        );
        assert_eq!(u.get("ID_INPUT_KEYBOARD").unwrap(), "1");
        assert_eq!(u.len(), 2);
        assert_eq!(dev_number("13:70\n"), Some((13, 70)));
        assert_eq!(dev_number("13"), None);
        assert!(is_input_sysname("input12"));
        assert!(!is_input_sysname("input"));
        assert!(!is_input_sysname("mouse0"));
        assert!(!is_input_sysname("input1a"));
    }

    #[test]
    fn scan_fake_tree() {
        let root = tempdir("scan");
        let sys = root.join("sys");
        let udev = root.join("udev");
        assert!(scan(&sys, &udev, &[]).unwrap().is_empty());

        add(
            &sys,
            &udev,
            &FakeInput {
                n: 0,
                devpath: "devices/platform/gpio-keys/input/input0".into(),
                uevent: "PRODUCT=19/1/1/100\nNAME=\"gpio-keys\"\nKEY=10000000000000 0\n",
                udev: &[("ID_INPUT", "1"), ("ID_INPUT_KEY", "1")],
            },
        )
        .unwrap();
        let kb_uevent = format!("PRODUCT=3/46d/c31c/110\nNAME=\"USB Keyboard\"\nKEY={FULL_KB}\n");
        add(
            &sys,
            &udev,
            &FakeInput {
                n: 7,
                devpath: "devices/platform/usb/1-1/0003:046D:C31C.0001/input/input7".into(),
                uevent: &kb_uevent,
                udev: &[("ID_INPUT", "1"), ("ID_INPUT_KEYBOARD", "1")],
            },
        )
        .unwrap();
        add(
            &sys,
            &udev,
            &FakeInput {
                n: 9,
                devpath: "devices/virtual/input/input9".into(),
                uevent: &kb_uevent,
                udev: &[("ID_INPUT_KEYBOARD", "1")],
            },
        )
        .unwrap();
        // The device-level db file is read too.
        fs::write(udev.join("+input:input7"), "E:ID_BUS=usb\n").unwrap();

        let devs = scan(&sys, &udev, &[]).unwrap();
        let names: Vec<_> = devs.iter().map(|d| d.sysname.as_str()).collect();
        assert_eq!(names, ["input0", "input7", "input9"]);
        assert_eq!(devs[0].verdict, Verdict::NotKeyboard);
        assert_eq!(devs[1].verdict, Verdict::Keyboard);
        assert_eq!(devs[1].props.get("ID_BUS").unwrap(), "usb");
        assert_eq!(
            devs[1].props.get("DEVPATH").unwrap(),
            "/devices/platform/usb/1-1/0003:046D:C31C.0001/input/input7"
        );
        assert_eq!(devs[2].verdict, Verdict::Virtual);
        assert_eq!(
            keyboards(&sys, &udev, &[]).unwrap(),
            ["USB Keyboard (input7)"]
        );
        assert!(keyboards(&sys, &udev, &["usb keyboard".into()])
            .unwrap()
            .is_empty());

        remove(&sys, &udev, 7).unwrap();
        assert!(keyboards(&sys, &udev, &[]).unwrap().is_empty());
        // No udev data: the tag is missing, so nothing qualifies.
        fs::remove_dir_all(&udev).unwrap();
        add(
            &sys,
            &root.join("other-udev"),
            &FakeInput {
                n: 3,
                devpath: "devices/usb/input/input3".into(),
                uevent: &kb_uevent,
                udev: &[("ID_INPUT_KEYBOARD", "1")],
            },
        )
        .unwrap();
        assert!(keyboards(&sys, &udev, &[]).unwrap().is_empty());
        assert_eq!(
            keyboards(&sys, &root.join("other-udev"), &[])
                .unwrap()
                .len(),
            1
        );
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn odd_files_do_not_panic() {
        let root = tempdir("odd");
        let sys = root.join("sys");
        let class = sys.join("class/input");
        fs::create_dir_all(class.join("input1/event1")).unwrap();
        fs::write(class.join("input1/uevent"), [0xff, 0xfe, b'\n', b'=', b'=']).unwrap();
        fs::write(class.join("input1/event1/dev"), "garbage").unwrap();
        // input2 has no uevent: skipped as vanished.
        fs::create_dir_all(class.join("input2")).unwrap();
        // A dangling link.
        std::os::unix::fs::symlink(root.join("nowhere"), class.join("input3")).unwrap();
        let devs = scan(&sys, &root.join("udev"), &[]).unwrap();
        assert_eq!(devs.len(), 1);
        assert_eq!(devs[0].verdict, Verdict::NotKeyboard);
        fs::remove_dir_all(&root).unwrap();
    }
}
