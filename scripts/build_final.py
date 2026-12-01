#!/usr/bin/env python3
"""Build a HyperOS 4 (Android 17) Skyward recovery image for Redmi K80 (zorn)."""

import argparse
import hashlib
import pathlib
import sys
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import pack_skyward


def parse_args() -> argparse.Namespace:
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Repack stock HyperOS 4 recovery.img with Skyward Recovery for Redmi K80 (zorn)."
    )
    parser.add_argument(
        "--stock",
        type=pathlib.Path,
        required=True,
        help="Path to stock HyperOS 4 recovery.img",
    )
    parser.add_argument(
        "--official",
        type=pathlib.Path,
        required=True,
        help="Path to official Skyward v0.5.0 zorn recovery.img (source of recovery binary & assets)",
    )
    parser.add_argument(
        "--config",
        type=pathlib.Path,
        default=repo_root / "config" / "zorn-OS4.0.0.12.XOKCNXM-NeoHyper.toml",
        help="Path to Skyward device.toml configuration",
    )
    parser.add_argument(
        "--stub",
        type=pathlib.Path,
        required=True,
        help="Path to compiled skyward_suspend_stub binary",
    )
    parser.add_argument(
        "--out",
        type=pathlib.Path,
        default=pathlib.Path("skyward-v0.5.0-zorn-OS4.0.0.12.XOKCNXM-NeoHyper-final.img"),
        help="Output recovery image path",
    )
    parser.add_argument(
        "--zip",
        type=pathlib.Path,
        default=None,
        help="Optional output .zip release archive path",
    )
    return parser.parse_args()


def build_image(
    stock_path: pathlib.Path,
    official_path: pathlib.Path,
    config_path: pathlib.Path,
    stub_path: pathlib.Path,
    out_img: pathlib.Path,
    out_zip: pathlib.Path | None,
) -> int:
    """Pack the final Skyward recovery image and optional zip archive."""
    pack_skyward.self_test(official_path)

    size = pack_skyward.partition_size(stock_path)
    img = pack_skyward.BootImage.parse(stock_path.read_bytes())
    rd = pack_skyward.Ramdisk.decode(img.ramdisk)

    for entry in rd.entries:
        if entry.name == "FFiles" or entry.name.startswith("twres"):
            raise ValueError(f"{stock_path} holds {entry.name}, which is not a stock recovery")

    sky_img = pack_skyward.BootImage.parse(official_path.read_bytes())
    sky_rd = pack_skyward.Ramdisk.decode(sky_img.ramdisk)

    def get_sky(name: str) -> bytes:
        entry = sky_rd.find(name)
        if entry is None:
            raise ValueError(f"{name} missing from {official_path}")
        return entry.data

    rd.replace("system/bin/recovery", get_sky("system/bin/recovery"))
    for cmd in pack_skyward.COMMANDS:
        rd.link(cmd, "recovery")

    rd.add("skyward/system-init", 0o755, get_sky("skyward/system-init"))
    rd.add("skyward/device.toml", 0o644, config_path.read_bytes())
    rd.add("skyward/MiSansVF.ttf", 0o644, get_sky("skyward/MiSansVF.ttf"))
    rd.add("skyward/KirkMono-Regular.ttf", 0o644, get_sky("skyward/KirkMono-Regular.ttf"))
    rd.add("skyward/KirkMono-OFL.txt", 0o644, get_sky("skyward/KirkMono-OFL.txt"))

    if rd.find("system/etc/task_profiles.json") is None:
        rd.add("system/etc/task_profiles.json", 0o644, get_sky("system/etc/task_profiles.json"))
    rd.add("system/etc/init/skyward-mtp.rc", 0o644, get_sky("system/etc/init/skyward-mtp.rc"))
    rd.add("system/bin/skyward_suspend_stub", 0o755, stub_path.read_bytes())

    prop_entry = rd.find("prop.default")
    if prop_entry is None:
        raise ValueError("prop.default is not in the ramdisk")
    props = pack_skyward.without_props(prop_entry.data, pack_skyward.BUILD_VERSION) + pack_skyward.PROP_APPEND
    rd.replace("prop.default", props)

    img.ramdisk = rd.encode()
    boot_bytes = img.to_bytes()
    final_bytes = pack_skyward.avb_footed(
        boot_bytes, "recovery", size, hashlib.sha256(boot_bytes).digest()
    )

    out_img.parent.mkdir(parents=True, exist_ok=True)
    out_img.write_bytes(final_bytes)
    img_sha = hashlib.sha256(final_bytes).hexdigest()
    out_sha = pathlib.Path(str(out_img) + ".sha256")
    out_sha.write_text(f"{img_sha}  {out_img.name}\n", encoding="utf-8")

    print(
        f"Wrote {out_img} ({len(img.kernel)} bytes kernel, {len(img.ramdisk)} bytes ramdisk, "
        f"{len(boot_bytes)} bytes bootimg, {len(final_bytes)} bytes total)"
    )
    print(f"IMG SHA-256: {img_sha}")

    if out_zip is not None:
        out_zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            zf.write(out_img, arcname=out_img.name)
        zip_sha = hashlib.sha256(out_zip.read_bytes()).hexdigest()
        print(f"Wrote {out_zip} ({out_zip.stat().st_size} bytes)")
        print(f"ZIP SHA-256: {zip_sha}")

    return 0


def main() -> int:
    args = parse_args()
    return build_image(
        stock_path=args.stock,
        official_path=args.official,
        config_path=args.config,
        stub_path=args.stub,
        out_img=args.out,
        out_zip=args.zip,
    )


if __name__ == "__main__":
    raise SystemExit(main())
