# XX-WM

> A minimalist Wayland shell for Linux phones. Text-first, gesture-driven,
> AMOLED black. No icon grids, anywhere.

**"WM" is the name, not the architecture.** phoc composites. XX-WM draws
every surface over it — home, lock, shade, switcher, calls. Same
relationship Phosh has to phoc. The volume/brightness keys drive an
in-shell HUD, not an external daemon.

Most mobile Linux shells are a desktop squeezed onto a phone. This goes the
other way. The Android suite is the rehearsal. This is the venue. Under
construction.

<p align="center">
  <img src="docs/images/home-screen.jpg" alt="XX-WM home screen" width="640">
</p>

![Theme presets](docs/images/theme-presets.jpg)

Python + GTK4/libadwaita. phoc on the FLX1s and Librem 5; river with the xxwm window manager (`wm/`) on the Pixel 9 Pro.
Config is plain text under `~/.config/xx-wm/`. Nothing phones home.

The shell is not a distro and not GNOME with a theme. Today it installs onto phoc-based systems
(postmarketOS, Mobian, FuriOS, PureOS); the target is the Pixel 9 Pro on Debian with river.

| Device | OS | Session |
|---|---|---|
| Furi Phone FLX1s | FuriOS | phoc |
| Librem 5 | PureOS | phoc |
| Pixel 9 Pro (target) | Debian | river + xxwm |

Read `design.md`, then `todo.md`, then `launcher/README.md`.

## License

MPL-2.0, like the rest of SpheniscaOS (see [`LICENSE`](../LICENSE)); docs are CC-BY-4.0. Third-party
parts keep their own licences: the GNOME on-screen keyboard layout
(`launcher/data/gnome-osk/us.json`) is GPL-3.0-or-later, and the Wayland protocol files
(`launcher/data/*.xml`, `wm/protocols/`) are MIT. Details in
[`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).
