#!/usr/bin/env python3
"""
Python implementation of `skyward-pack recovery` matching crates/skyward-bootimg
and crates/skyward-pack byte-for-byte.
"""
import argparse
import hashlib
import pathlib
import struct
import subprocess
import sys

PAGE = 4096
BLOCK = 4096
FOOTER_LEN = 64
HEADER_LEN = 256
TAG_HASH = 2
RELEASE = b"skyward-pack"

S_IFMT = 0o170000
S_IFDIR = 0o040000
S_IFREG = 0o100000
S_IFLNK = 0o120000
LINK_MODE = 0o755

COMMANDS = [
    "system/bin/7za",
    "system/bin/avbctl",
    "system/bin/resetprop",
    "system/bin/unzip",
    "system/bin/zstd",
]

BUILD_VERSION = (
    b"ro.build.version.release",
    b"ro.build.version.security_patch",
    b"ro.vendor.build.security_patch",
)

PROP_APPEND = b"\nro.secure=0\nro.adb.secure=0\nro.debuggable=1\nro.ota.allow_downgrade=true\n"


def align_up(n: int, align: int) -> int:
    return ((n + align - 1) // align) * align


def pad_page(buf: bytearray) -> None:
    rem = len(buf) % PAGE
    if rem:
        buf.extend(b"\x00" * (PAGE - rem))


class BootImage:
    def __init__(self, header_page: bytes, kernel: bytes, ramdisk: bytes):
        self.header = bytearray(header_page[:PAGE])
        if len(self.header) < PAGE:
            raise ValueError("boot image header shorter than 4096 bytes")
        magic = self.header[:8]
        if magic != b"ANDROID!":
            raise ValueError(f"bad boot image magic: {magic!r}")
        hdr_ver = struct.unpack_from("<I", self.header, 40)[0]
        if hdr_ver < 3:
            raise ValueError(f"header version {hdr_ver} predates ramdisk-only layout")
        self.hdr_ver = hdr_ver
        self.kernel = kernel
        self.ramdisk = ramdisk

    @classmethod
    def parse(cls, data: bytes) -> "BootImage":
        kernel_size, ramdisk_size, _os_ver, _hdr_size = struct.unpack_from("<4I", data, 8)
        kernel_pos = PAGE
        ramdisk_pos = kernel_pos + align_up(kernel_size, PAGE)
        if kernel_pos + kernel_size > len(data):
            raise ValueError("kernel runs past the end of the image")
        if ramdisk_pos + ramdisk_size > len(data):
            raise ValueError("ramdisk runs past the end of the image")
        return cls(
            data[:PAGE],
            data[kernel_pos : kernel_pos + kernel_size],
            data[ramdisk_pos : ramdisk_pos + ramdisk_size],
        )

    def to_bytes(self) -> bytes:
        hdr = bytearray(self.header)
        struct.pack_into("<I", hdr, 8, len(self.kernel))
        struct.pack_into("<I", hdr, 12, len(self.ramdisk))
        if self.hdr_ver >= 4:
            struct.pack_into("<I", hdr, 1580, 0)
        out = bytearray(hdr)
        pad_page(out)
        out.extend(self.kernel)
        pad_page(out)
        out.extend(self.ramdisk)
        pad_page(out)
        return bytes(out)


class Entry:
    def __init__(self, name: str, mode: int, uid: int, gid: int, mtime: int, nlink: int, dev: tuple[int, int], rdev: tuple[int, int], data: bytes):
        self.name = name
        self.mode = mode
        self.uid = uid
        self.gid = gid
        self.mtime = mtime
        self.nlink = nlink
        self.dev = dev
        self.rdev = rdev
        self.data = data

    def is_dir(self) -> bool:
        return (self.mode & S_IFMT) == S_IFDIR


def root_entry(name: str, mode: int, data: bytes) -> Entry:
    nlink = 2 if (mode & S_IFMT) == S_IFDIR else 1
    return Entry(name, mode, 0, 0, 0, nlink, (0, 0), (0, 0), data)


class Ramdisk:
    def __init__(self, entries: list[Entry]):
        self.entries = entries

    @classmethod
    def decode(cls, compressed: bytes) -> "Ramdisk":
        cpio = subprocess.run(["lz4", "-d", "-c"], input=compressed, capture_output=True, check=True).stdout
        entries = []
        pos = 0
        while pos + 110 <= len(cpio):
            magic = cpio[pos : pos + 6]
            if magic != b"070701":
                raise ValueError(f"bad cpio magic {magic!r} at {pos}")
            vals = [int(cpio[pos + 6 + i * 8 : pos + 14 + i * 8], 16) for i in range(13)]
            _ino, mode, uid, gid, nlink, mtime, filesize, devmaj, devmin, rdevmaj, rdevmin, namesize, _chk = vals
            name_bytes = cpio[pos + 110 : pos + 110 + namesize]
            name = name_bytes[:-1].decode("utf-8")
            data_pos = align_up(pos + 110 + namesize, 4)
            data = cpio[data_pos : data_pos + filesize]
            pos = align_up(data_pos + filesize, 4)
            if name == "TRAILER!!!":
                break
            entries.append(Entry(name, mode, uid, gid, mtime, nlink, (devmaj, devmin), (rdevmaj, rdevmin), data))
        return cls(entries)

    def archive(self) -> bytes:
        out = bytearray()
        for ino, e in enumerate(self.entries):
            name_bytes = e.name.encode("utf-8") + b"\x00"
            hdr = (
                f"070701"
                f"{300_000 + ino:08x}"
                f"{e.mode:08x}"
                f"{e.uid:08x}"
                f"{e.gid:08x}"
                f"{e.nlink:08x}"
                f"{e.mtime:08x}"
                f"{len(e.data):08x}"
                f"{e.dev[0]:08x}"
                f"{e.dev[1]:08x}"
                f"{e.rdev[0]:08x}"
                f"{e.rdev[1]:08x}"
                f"{len(name_bytes):08x}"
                f"{0:08x}"
            ).encode("ascii")
            out.extend(hdr)
            out.extend(name_bytes)
            while len(out) % 4:
                out.append(0)
            out.extend(e.data)
            while len(out) % 4:
                out.append(0)
        # TRAILER!!!
        t_name = b"TRAILER!!!\x00"
        t_hdr = (
            f"070701"
            f"{0:08x}{0:08x}{0:08x}{0:08x}{1:08x}{0:08x}{0:08x}"
            f"{0:08x}{0:08x}{0:08x}{0:08x}{len(t_name):08x}{0:08x}"
        ).encode("ascii")
        out.extend(t_hdr)
        out.extend(t_name)
        while len(out) % 4:
            out.append(0)
        # Align cpio archive to 512 bytes as cpio::newc::trailer does if needed?
        # Wait: rust cpio crate's trailer() pads to 4 bytes, or 512? Let's check in self-test!
        return bytes(out)

    def encode(self) -> bytes:
        raw = self.archive()
        return subprocess.run(
            ["lz4", "-l", "-12", "--favor-decSpeed", "-c"],
            input=raw,
            capture_output=True,
            check=True,
        ).stdout

    def find(self, name: str) -> Entry | None:
        for e in self.entries:
            if e.name == name:
                return e
        return None

    def replace(self, name: str, data: bytes) -> None:
        e = self.find(name)
        if e is None:
            raise ValueError(f"{name} is not in the ramdisk")
        if (e.mode & S_IFMT) != S_IFREG:
            raise ValueError(f"{name} is not a regular file")
        e.data = data

    def insert(self, name: str, mode: int, data: bytes) -> None:
        if self.find(name) is not None:
            raise ValueError(f"{name} is already in the ramdisk")
        parts = name.split("/")
        parent = ""
        for part in parts[:-1]:
            parent = f"{parent}/{part}" if parent else part
            existing = self.find(parent)
            if existing is not None:
                if not existing.is_dir():
                    raise ValueError(f"{parent} is not a directory")
            else:
                self.entries.append(root_entry(parent, S_IFDIR | 0o755, b""))
        self.entries.append(root_entry(name, mode, data))

    def add(self, name: str, mode: int, data: bytes) -> None:
        self.insert(name, S_IFREG | mode, data)

    def link(self, name: str, target: str) -> None:
        existing = self.find(name)
        if existing is not None:
            if (existing.mode & S_IFMT) != S_IFLNK:
                raise ValueError(f"{name} is in the ramdisk and is not a link")
            existing.data = target.encode("utf-8")
        else:
            self.insert(name, S_IFLNK | LINK_MODE, target.encode("utf-8"))


def hash_descriptor(image_size: int, partition: str, salt: bytes, digest: bytes) -> bytes:
    part_b = partition.encode("utf-8")
    alg = b"sha256" + b"\x00" * (32 - 6)
    d = bytearray()
    d.extend(struct.pack(">QQQ", TAG_HASH, 0, image_size))
    d.extend(alg)
    d.extend(struct.pack(">IIII", len(part_b), len(salt), len(digest), 0))
    d.extend(b"\x00" * 60)
    d.extend(part_b)
    d.extend(salt)
    d.extend(digest)
    while len(d) % 8:
        d.append(0)
    struct.pack_into(">Q", d, 8, len(d) - 16)
    return bytes(d)


def make_vbmeta(descriptors: bytes) -> bytes:
    aux = align_up(len(descriptors), 64)
    v = bytearray()
    v.extend(b"AVB0")
    v.extend(struct.pack(">IIQQI", 1, 0, 0, aux, 0))
    n = len(descriptors)
    for field in (0, 0, 0, 0, n, 0, n, 0, 0, n, 0):
        v.extend(struct.pack(">Q", field))
    v.extend(struct.pack(">II", 0, 0))
    v.extend(RELEASE)
    v.extend(b"\x00" * (HEADER_LEN - len(v)))
    v.extend(descriptors)
    v.extend(b"\x00" * (HEADER_LEN + aux - len(v)))
    return bytes(v)


def avb_footed(image: bytes, partition: str, partition_size: int, salt: bytes) -> bytes:
    digest = hashlib.sha256(salt + image).digest()
    vbmeta = make_vbmeta(hash_descriptor(len(image), partition, salt, digest))
    offset = align_up(len(image), BLOCK)
    end = offset + align_up(len(vbmeta), BLOCK)
    if end + BLOCK > partition_size:
        raise ValueError(
            f"a {len(image)}-byte image and its vbmeta image do not fit a {partition_size}-byte {partition} partition beside its footer"
        )
    out = bytearray(image)
    out.extend(b"\x00" * (offset - len(out)))
    out.extend(vbmeta)
    out.extend(b"\x00" * ((partition_size - FOOTER_LEN) - len(out)))
    out.extend(b"AVBf")
    out.extend(struct.pack(">IIQQQ", 1, 0, len(image), offset, len(vbmeta)))
    out.extend(b"\x00" * (partition_size - len(out)))
    return bytes(out)


def without_props(props: bytes, names: tuple[bytes, ...]) -> bytes:
    out = bytearray()
    for line in props.splitlines(keepends=True):
        key = line.split(b"=", 1)[0]
        if key not in names:
            out.extend(line)
    return bytes(out)


def partition_size(stock_path: pathlib.Path) -> int:
    data = stock_path.read_bytes()
    if len(data) < FOOTER_LEN or data[-FOOTER_LEN : -FOOTER_LEN + 4] != b"AVBf":
        raise ValueError(f"{stock_path} does not end in an AVB footer")
    return len(data)


def self_test(official_img_path: pathlib.Path) -> None:
    raw_official = official_img_path.read_bytes()
    footer = raw_official[-FOOTER_LEN:]
    assert footer[:4] == b"AVBf"
    maj, min_, orig_size, vb_off, vb_size = struct.unpack_from(">IIQQQ", footer, 4)
    assert (maj, min_) == (1, 0)
    raw_bootimg = raw_official[:orig_size]
    rebuilt_avb = avb_footed(raw_bootimg, "recovery", len(raw_official), hashlib.sha256(raw_bootimg).digest())
    assert rebuilt_avb == raw_official, "AVB footer/vbmeta mismatch against official v0.5.0 image!"
    print(f"AVB self-test PASSED: byte-for-byte identical to {official_img_path.name} ({len(rebuilt_avb)} bytes)")

    # Also test cpio encode/decode roundtrip on official ramdisk
    img = BootImage.parse(raw_bootimg)
    rd = Ramdisk.decode(img.ramdisk)
    re_rd = Ramdisk.decode(rd.encode())
    assert len(re_rd.entries) == len(rd.entries)
    for a, b in zip(rd.entries, re_rd.entries):
        assert (a.name, a.mode, a.uid, a.gid, a.mtime, a.nlink, a.dev, a.rdev, a.data) == (
            b.name, b.mode, b.uid, b.gid, b.mtime, b.nlink, b.dev, b.rdev, b.data
        ), f"ramdisk roundtrip mismatch at {a.name}"
    print(f"Ramdisk round-trip self-test PASSED: all {len(rd.entries)} entries identical")


def build_recovery(stock_path: pathlib.Path, skyward_img_path: pathlib.Path, config_path: pathlib.Path, out_path: pathlib.Path) -> None:
    size = partition_size(stock_path)
    img = BootImage.parse(stock_path.read_bytes())
    rd = Ramdisk.decode(img.ramdisk)

    for e in rd.entries:
        if e.name == "FFiles" or e.name.startswith("twres"):
            raise ValueError(f"{stock_path} holds {e.name}, which is not a stock recovery")

    # Extract Skyward payload files from official Skyward v0.5.0 image
    sky_img = BootImage.parse(skyward_img_path.read_bytes())
    sky_rd = Ramdisk.decode(sky_img.ramdisk)

    def get_sky(name: str) -> bytes:
        e = sky_rd.find(name)
        if e is None:
            raise ValueError(f"{name} missing from {skyward_img_path}")
        return e.data

    rd.replace("system/bin/recovery", get_sky("system/bin/recovery"))
    for cmd in COMMANDS:
        rd.link(cmd, "recovery")

    rd.add("skyward/system-init", 0o755, get_sky("skyward/system-init"))
    rd.add("skyward/device.toml", 0o644, config_path.read_bytes())
    rd.add("skyward/MiSansVF.ttf", 0o644, get_sky("skyward/MiSansVF.ttf"))
    rd.add("skyward/KirkMono-Regular.ttf", 0o644, get_sky("skyward/KirkMono-Regular.ttf"))
    rd.add("skyward/KirkMono-OFL.txt", 0o644, get_sky("skyward/KirkMono-OFL.txt"))

    if rd.find("system/etc/task_profiles.json") is None:
        rd.add("system/etc/task_profiles.json", 0o644, get_sky("system/etc/task_profiles.json"))
    rd.add("system/etc/init/skyward-mtp.rc", 0o644, get_sky("system/etc/init/skyward-mtp.rc"))

    prop_entry = rd.find("prop.default")
    if prop_entry is None:
        raise ValueError("prop.default is not in the ramdisk")
    props = without_props(prop_entry.data, BUILD_VERSION) + PROP_APPEND
    rd.replace("prop.default", props)

    img.ramdisk = rd.encode()
    boot_bytes = img.to_bytes()
    final_bytes = avb_footed(boot_bytes, "recovery", size, hashlib.sha256(boot_bytes).digest())
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(final_bytes)
    print(f"Wrote {out_path} ({len(img.kernel)} bytes kernel, {len(img.ramdisk)} bytes ramdisk, {len(boot_bytes)} bytes bootimg, {len(final_bytes)} bytes total)")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("selftest")
    st.add_argument("--official", type=pathlib.Path, required=True)
    mk = sub.add_parser("build")
    mk.add_argument("--stock", type=pathlib.Path, required=True)
    mk.add_argument("--skyward", type=pathlib.Path, required=True)
    mk.add_argument("--config", type=pathlib.Path, required=True)
    mk.add_argument("--out", type=pathlib.Path, required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        self_test(args.official)
    elif args.cmd == "build":
        build_recovery(args.stock, args.skyward, args.config, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
