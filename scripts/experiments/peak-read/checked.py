"""Negative controls and guarded read reuse for a single four-layer request."""

import os
import statistics
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from bench import Reader, make, once, q


def stamp(path):
    stat = os.stat(path)
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)


class RequestReader:
    """Experimental adapter only. Use a fresh instance for each request."""

    def __init__(self):
        self.last = None
        self.reads = 0

    def __call__(self, path, *, index_only=False):
        if not index_only:
            return Reader(path)
        key = (path, stamp(path))
        if self.last is not None and self.last[0] == key:
            return self.last[1]
        self.last = None
        self.reads += 1
        ra = Reader(path, index_only=True)
        if ra.magic == b"QPK1" and stamp(path) == key[1]:
            self.last = (key, ra)
        return ra


def replacement(media):
    make(media, 2, 1)
    path = Path(str(media) + ".quapeaks")
    original = path.read_bytes()
    modified = original[:-1] + bytes([original[-1] ^ 1])
    initial = path.stat()
    old = q.load_self_wave_payload(media)

    def swap(payload):
        tmp = path.with_suffix(".part")
        tmp.write_bytes(payload)
        os.utime(tmp, ns=(initial.st_atime_ns, initial.st_mtime_ns))
        os.replace(tmp, path)

    # A path-only cache silently reuses the old bytes after atomic replacement.
    cached = Reader(str(path), index_only=True)
    swap(modified)
    changed = q.load_self_wave_payload(media)
    assert old and changed and changed != old
    with patch.object(q, "ReapeaksFile", return_value=cached):
        assert q.load_self_wave_payload(media) == old
    swap(original)
    checked = RequestReader()
    with patch.object(q, "ReapeaksFile", checked):
        assert q.load_self_wave_payload(media) == old
        assert q.load_self_wave_payload(media) == old and checked.reads == 1
        swap(modified)
        assert q.load_self_wave_payload(media) == changed and checked.reads == 2
        path.write_bytes(original[:-1])
        assert q.load_self_wave_payload(media) is None
        swap(original)
        assert q.load_self_wave_payload(media) == old
        media.write_bytes(b"new media")
        assert q.load_self_wave_payload(media) is None
        media.write_bytes(b"synthetic reference only")
        os.utime(media, ns=(initial.st_atime_ns, initial.st_mtime_ns))
        path.unlink()
        assert q.load_self_wave_payload(media) is None
    print(
        "path-only stale reproduced, guarded replacement, truncation, recovery, media change, and deletion passed",
        flush=True,
    )


def compare(media):
    make(media, 2, int(sys.argv[2]) if len(sys.argv) > 2 else 30)
    ref, _ = once(media, "python")
    logs = {"three": [], "path": [], "guarded": []}
    for i in range(int(sys.argv[3]) if len(sys.argv) > 3 else 2):
        order = list(logs)
        for name in order[i % 3 :] + order[: i % 3]:
            if name == "guarded":
                checked = RequestReader()
                with patch.object(q, "ReapeaksFile", checked):
                    result, t = once(media, "three")
                assert checked.reads == 1
            else:
                result, t = once(media, "three" if name == "three" else "reuse")
            assert result == ref
            logs[name].append(t)
    print(
        {
            name: round(statistics.median(row[-1] for row in rows), 2)
            for name, rows in logs.items()
        }
    )


if __name__ == "__main__":
    if sys.version_info[:2] != (3, 11) or not __debug__:
        raise RuntimeError("Use Python 3.11 with assertions enabled")
    with tempfile.TemporaryDirectory(dir=".") as folder:
        m = Path(folder).resolve() / "synthetic.wav"
        replacement(m)
        compare(m)
