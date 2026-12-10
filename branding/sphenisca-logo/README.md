# sphenisca-logo

The SpheniscaOS logo: the crowned penguin. This is the owner's own art, Sphenisca Regia LLC's, and a
trademark of Sphenisca Regia LLC (`TRADEMARKS.md`). The MPL-2.0 of the source code grants no rights to it
(MPL-2.0 § 2.3).

- `mark.png` is the source, copied byte for byte from the owner's brand sources
  (`penguin-crown/mark.png`, 520x540, RGB on pure black; sha256
  `d24261445581dbb3c331fa9dd4ca88ba3db165cf8f19158e80080cf620f50103`).
- `hicolor/<N>x<N>/apps/sphenisca-logo.png` are the icons. `scripts/alarm/make-rootfs.sh` installs them as
  `/usr/share/icons/hicolor/<N>x<N>/apps/sphenisca-logo.png`. `LOGO=sphenisca-logo` in
  `scripts/alarm/os-release` names them (os-release(5); docs/alarm-base.md 4.1.1).

The icons are the source, only padded to a square on the same pure black (10 px left and right) and
scaled. Nothing is drawn, traced or added. Do not change the art; to make new sizes, rerun the commands
below on `mark.png`.

## How the icons were made

ImageMagick 7.1.2-36, in this directory (2026-12-09):

```sh
for n in 16 24 32 48 64 128 256 512; do
    mkdir -p hicolor/${n}x${n}/apps
    magick mark.png -background black -gravity center -extent 540x540 \
        -filter Lanczos -resize ${n}x${n} -strip -define png:exclude-chunks=date,time \
        PNG24:hicolor/${n}x${n}/apps/sphenisca-logo.png
done
```

- `-extent 540x540` pads the 520x540 source to a square, centred, with black (`#000000`).
- `-filter Lanczos` is the scaling filter.
- `-strip` and `exclude-chunks=date,time` leave no metadata or timestamps, so rerunning the commands
  gives the same bytes.
- `PNG24:` keeps the files 8-bit RGB, like the source.

At 16x16 the logo reads only as a gold crown over a grey shape; from 24x24 the penguin shows.
