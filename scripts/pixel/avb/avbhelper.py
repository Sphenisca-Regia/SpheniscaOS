#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""What avb.sh needs that the avbtool command line does not offer.

It uses the pinned AOSP avbtool as a library (never a copy of it): the path
is given with --avbtool, and its SHA-256 must match --avbtool-sha256. Run it
with `python3 -I`. Nothing here talks to a phone.

    avbhelper.py ... stock-descs STOCK_VBMETA OUT PART...
        Write an unsigned vbmeta image (algorithm NONE) that carries only the
        hash descriptors of PART... copied from STOCK_VBMETA, for
        `avbtool make_vbmeta_image --include_descriptors_from_image OUT`.
    avbhelper.py ... check-vbmeta VBMETA KEY IMGDIR [--stock STOCK_VBMETA]
        Verify a vbmeta image as `avbtool verify_image` does: signature, the
        embedded key against KEY, every hash, hashtree and chain descriptor
        against IMGDIR/<partition>.img. Descriptors whose partition has no
        image in IMGDIR must be byte-identical to the same descriptor in
        STOCK_VBMETA (the firmware partitions we never build).
    avbhelper.py ... verity-params IMAGE
        Print the dm-verity parameters of IMAGE's hashtree descriptor as
        shell assignments (for veritysetup and the initramfs).
    avbhelper.py ... summary IMAGE
        Print one line per descriptor, for tests and the build log.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import sys


def load_avbtool(path: str, want_sha: str):
    with open(path, "rb") as f:
        have = hashlib.sha256(f.read()).hexdigest()
    if have != want_sha:
        sys.exit(f"error: {path} has SHA-256 {have}, pinned {want_sha}")
    spec = importlib.util.spec_from_file_location("avbtool", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse(avb, path: str):
    if not os.path.isfile(path):
        sys.exit(f"error: no file {path}")
    image = avb.ImageHandler(path, read_only=True)
    footer, header, descs, _ = avb.Avb()._parse_image(image)
    return image, footer, header, descs


def named(descs):
    return {d.partition_name: d for d in descs if hasattr(d, "partition_name")}


def cmd_stock_descs(avb, a) -> int:
    _, _, _, descs = parse(avb, a.stock)
    hashes = {d.partition_name: d for d in descs if isinstance(d, avb.AvbHashDescriptor)}
    missing = [p for p in a.parts if p not in hashes]
    if missing:
        sys.exit(f"error: {a.stock} has no hash descriptor for: {' '.join(missing)}")
    chosen = [hashes[p] for p in a.parts]
    blob = avb.Avb()._generate_vbmeta_blob(
        "NONE", None, None, chosen, None, None, 0, 0, 0, None, None, None,
        None, None, None, None, None, None, None, 0)
    with open(a.out, "wb") as f:
        f.write(blob)
    for d in chosen:
        print(f"copied hash descriptor: {d.partition_name} ({d.image_size} bytes)")
    return 0


def cmd_check_vbmeta(avb, a) -> int:
    image, footer, header, descs = parse(avb, a.vbmeta)
    offset = footer.vbmeta_offset if footer else 0
    image.seek(offset)
    blob = image.read(header.SIZE + header.authentication_data_block_size
                      + header.auxiliary_data_block_size)
    alg, _ = avb.lookup_algorithm_by_type(header.algorithm_type)
    if alg == "NONE":
        sys.exit(f"error: {a.vbmeta} is not signed")
    if not avb.verify_vbmeta_signature(header, blob):
        sys.exit(f"error: signature check failed for {a.vbmeta}")
    k0 = header.SIZE + header.authentication_data_block_size + header.public_key_offset
    if blob[k0:k0 + header.public_key_size] != avb.RSAPublicKey(a.key).encode():
        sys.exit(f"error: {a.vbmeta} is not signed by {a.key}")
    if header.flags != 0:
        sys.exit(f"error: {a.vbmeta} has flags {header.flags}; a locked install needs 0")
    print(f"vbmeta: {alg} signature by {os.path.basename(a.key)} verified; "
          f"rollback index {header.rollback_index} at location {header.rollback_index_location}")
    stock = named(parse(avb, a.stock)[3]) if a.stock else {}
    ext = ".img"
    for d in descs:
        name = getattr(d, "partition_name", None)
        if name is None:
            continue
        path = os.path.join(a.imgdir, name + ext)
        if os.path.exists(path):
            if isinstance(d, avb.AvbChainPartitionDescriptor):
                # As libavb does: the chained image must be signed by the
                # key the descriptor carries, and its own descriptors must
                # verify against its data.
                cimg, cfoot, chdr, _ = parse(avb, path)
                cimg.seek(cfoot.vbmeta_offset if cfoot else 0)
                cblob = cimg.read(chdr.SIZE + chdr.authentication_data_block_size
                                  + chdr.auxiliary_data_block_size)
                c0 = chdr.SIZE + chdr.authentication_data_block_size + chdr.public_key_offset
                if cblob[c0:c0 + chdr.public_key_size] != d.public_key:
                    sys.exit(f"error: {path} is not signed by the key in the chain descriptor")
                avb.Avb().verify_image(path, None, None, False, False)
                if chdr.rollback_index_location not in (0, d.rollback_index_location):
                    print(f"note: {name}: footer location {chdr.rollback_index_location}, "
                          f"chain location {d.rollback_index_location} (libavb uses the chain's)")
            elif not d.verify(a.imgdir, ext, {}, image, False):
                sys.exit(f"error: descriptor for {name} does not verify against {path}")
            print(f"{name}: verified against {path}")
        elif name in stock and stock[name].encode() == d.encode():
            print(f"{name}: no image here; descriptor identical to the stock one")
        else:
            sys.exit(f"error: {name}: no {path}, and not a copy of a stock descriptor")
    return 0


def cmd_verity_params(avb, a) -> int:
    _, _, _, descs = parse(avb, a.image)
    trees = [d for d in descs if isinstance(d, avb.AvbHashtreeDescriptor)]
    if len(trees) != 1:
        sys.exit(f"error: {a.image} has {len(trees)} hashtree descriptors, want 1")
    t = trees[0]
    print(f"VERITY_PARTITION={t.partition_name}")
    print(f"VERITY_VERSION={t.dm_verity_version}")
    print(f"VERITY_HASH_ALG={t.hash_algorithm}")
    print(f"VERITY_DATA_BLOCK_SIZE={t.data_block_size}")
    print(f"VERITY_HASH_BLOCK_SIZE={t.hash_block_size}")
    print(f"VERITY_DATA_BLOCKS={t.image_size // t.data_block_size}")
    print(f"VERITY_HASH_OFFSET={t.tree_offset}")
    print(f"VERITY_SALT={t.salt.hex()}")
    print(f"VERITY_ROOT_HASH={t.root_digest.hex()}")
    return 0


def cmd_summary(avb, a) -> int:
    _, footer, header, descs = parse(avb, a.image)
    alg, _ = avb.lookup_algorithm_by_type(header.algorithm_type)
    print(f"header alg={alg} rollback={header.rollback_index} "
          f"location={header.rollback_index_location} flags={header.flags} "
          f"footer={'yes' if footer else 'no'}")
    for d in descs:
        kind = type(d).__name__.replace("Avb", "").replace("Descriptor", "")
        extra = ""
        if isinstance(d, avb.AvbChainPartitionDescriptor):
            extra = f" location={d.rollback_index_location} key_sha1={hashlib.sha1(d.public_key).hexdigest()}"
        elif isinstance(d, avb.AvbHashDescriptor):
            extra = f" size={d.image_size}"
        elif isinstance(d, avb.AvbPropertyDescriptor):
            extra = f" {d.key}={d.value.decode(errors='replace')}"
        print(f"{kind} {getattr(d, 'partition_name', '-')}{extra}")
    return 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--avbtool", required=True)
    p.add_argument("--avbtool-sha256", required=True)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stock-descs")
    s.add_argument("stock")
    s.add_argument("out")
    s.add_argument("parts", nargs="+")
    s = sub.add_parser("check-vbmeta")
    s.add_argument("vbmeta")
    s.add_argument("key")
    s.add_argument("imgdir")
    s.add_argument("--stock")
    s = sub.add_parser("verity-params")
    s.add_argument("image")
    s = sub.add_parser("summary")
    s.add_argument("image")
    a = p.parse_args(argv)
    avb = load_avbtool(a.avbtool, a.avbtool_sha256)
    try:
        return {"stock-descs": cmd_stock_descs, "check-vbmeta": cmd_check_vbmeta,
                "verity-params": cmd_verity_params, "summary": cmd_summary}[a.cmd](avb, a)
    except avb.AvbError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
