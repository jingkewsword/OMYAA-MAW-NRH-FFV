"""Run with CPython 3.11: python bench.py PATH_TO_MAW_CHECKOUT [seconds] [rounds]."""

import base64
import contextlib
import json
import math
import random
import statistics
import struct
import sys
import tempfile
import time
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

import peak_read_lab as native

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from maw import quapeaks as q
from maw.waveform import media_signature

Reader = q.ReapeaksFile
wave_py = q._wave_peak_bytes
loud_py = q.extract_loudness_stats
spec_py = q.extract_spectral_payload


def wave(ra, mip):
    if ra.magic != b"QPK1":
        return wave_py(ra, mip)
    return native.wave(ra.data, mip.data_offset, mip.peak_count, ra.channels)


def loud(path, media, *, audio_track=0, require_matching_media=False):
    ra = q.ReapeaksFile(str(path), index_only=True)
    if ra.magic != b"QPK1":
        return loud_py(
            path,
            media,
            audio_track=audio_track,
            require_matching_media=require_matching_media,
        )
    if require_matching_media and not ra.matches_media(media):
        return None
    mip = max(ra.loudness_mipmaps(), key=lambda m: m.peak_count, default=None)
    if mip is None:
        return None
    stats = native.levels(ra.data, mip.data_offset, mip.peak_count, ra.channels)
    if not stats:
        return None
    total, peak, mean, rms, p95 = stats
    return {
        "schema": q.LOUDNESS_SCHEMA,
        "bin_count": total,
        "channels": ra.channels,
        "audio_track": audio_track,
        "max": peak,
        "mean": mean,
        "rms": rms,
        "p95": p95,
        "source": media_signature(media),
    }


def spec(
    path, media, *, peaks_per_second=100, audio_track=0, require_matching_media=False
):
    ra = q.ReapeaksFile(str(path), index_only=True)
    if ra.magic != b"QPK1":
        return spec_py(
            path,
            media,
            peaks_per_second=peaks_per_second,
            audio_track=audio_track,
            require_matching_media=require_matching_media,
        )
    if require_matching_media and not ra.matches_media(media):
        return None
    pairs = q._paired_spectral_rates(ra)
    if not pairs:
        return None
    div = (
        max(1, round(ra.sample_rate / peaks_per_second))
        if peaks_per_second and peaks_per_second > 0
        else 0
    )
    rate, mip = min(pairs, key=lambda pair: abs(pair[0] - div))
    packed = native.spectral(ra.data, mip.data_offset, mip.peak_count, ra.channels)
    return {
        "schema": q.SPECTRAL_SCHEMA,
        "encoding": q.SPECTRAL_ENCODING,
        "sample_rate": ra.sample_rate,
        "division": rate,
        "peak_count": mip.peak_count,
        "audio_track": audio_track,
        "source": media_signature(media),
        "data": base64.b64encode(packed).decode("ascii"),
    }


def once(media, mode):
    # One read-only snapshot per call, not a persistent cache. Files are
    # immutable during this experiment. Production needs replacement checks.
    cache = {}

    def indexed(path, *, index_only=False):
        if not index_only:
            return Reader(path)
        if path not in cache:
            cache[path] = Reader(path, index_only=True)
        return cache[path]

    with contextlib.ExitStack() as ctx:
        if mode not in ("python", "reuse_py"):
            ctx.enter_context(patch.object(q, "_wave_peak_bytes", wave))
            ctx.enter_context(patch.object(q, "extract_loudness_stats", loud))
        if mode in ("three", "reuse"):
            ctx.enter_context(patch.object(q, "extract_spectral_payload", spec))
        if mode in ("reuse", "reuse_two", "reuse_py"):
            ctx.enter_context(patch.object(q, "ReapeaksFile", indexed))
        ts = [time.perf_counter_ns()]
        result = []
        for call in (
            q.load_self_wave_payload,
            q.load_spectral_payload,
            q.load_waveform_payload,
            q.load_loudness_stats,
        ):
            result.append(call(media))
            ts.append(time.perf_counter_ns())
        assert all(result)
        return json.dumps(result, allow_nan=False, sort_keys=True), [
            round((b - a) / 1e6, 3) for a, b in pairwise(ts)
        ] + [round((ts[-1] - ts[0]) / 1e6, 3)]


def make(media, ch, secs):
    r = random.Random(500 + ch)
    media.write_bytes(b"synthetic reference only")
    n = secs * 300
    with Path(str(media) + ".quapeaks").open("wb") as f:
        f.write(
            struct.pack(
                "<4sBBiII",
                b"QPK1",
                ch,
                4,
                48000,
                int(media.stat().st_mtime),
                media.stat().st_size,
            )
        )
        f.writelines(
            struct.pack("<ii", kind, rows)
            for kind, rows in [
                (160, n),
                (q.DIV_SPECTRAL, n),
                (q.DIV_LOUDNESS, secs * 40),
                (q.DIV_SELF_WAVE, secs * 100),
            ]
        )
        for start in range(0, n * ch, 65536):
            data = bytearray(r.randbytes(min(n * ch - start, 65536) * 4))
            data[1::4] = data[1::4].translate(bytes(i & 127 for i in range(256)))
            data[3::4] = data[3::4].translate(bytes(i | 128 for i in range(256)))
            f.write(data)
        for start in range(0, n * ch, 65536):
            f.write(r.randbytes(min(n * ch - start, 65536) * 4))
        for start in range(0, secs * 40 * ch, 4096):
            size = min(secs * 40 * ch - start, 4096)
            f.write(struct.pack(f"<{size}f", *(r.random() for _ in range(size))))
        f.write(struct.pack("<II", 1000, 10) + b"\x81\x7f" * (secs * 100))


def verify():
    # Quantization is an integer operation. Include both ends and exact ties.
    shorts = range(-32768, 32768)
    pairs = b"".join(struct.pack("<hh", x, x) for x in shorts)
    assert native.wave(pairs, 0, 65536, 1) == b"".join(
        bytes([q._wave_to_int8(x) & 255]) * 2 for x in shorts
    )
    for fn in (native.wave, native.levels, native.spectral):
        for args in [
            (b"", 0, 1, 1),
            (b"1234", 1, 1, 1),
            (b"", 0, 0, 0),
            (b"", 0, 0, 256),
            (b"", 0, 2**63, 6),
        ]:
            try:
                fn(*args)
            except (ValueError, OverflowError):
                continue
            raise AssertionError(args)
    for zeros in ([0.0] * 18 + [-0.0, 0.0], [0.0] * 19 + [-0.0]):
        stats = native.levels(struct.pack("<20f", *zeros), 0, 20, 1)
        assert json.dumps([stats[1], stats[4]]) == json.dumps(
            [sorted(zeros)[-1], sorted(zeros)[18]]
        )
    r = random.Random(93)
    for ch in [1, 2, 6]:
        for n in [0, 1, 19, 20, 21, 65535, 65536, 65537]:
            raw = b"abc" + r.randbytes(4 * n * ch) + b"xx"
            ra = Reader.__new__(Reader)
            ra.data, ra.magic, ra.channels, ra.is_v12 = raw, b"QPK1", ch, False
            m = q.MipMap(160, n, "wave", data_offset=3)
            assert wave_py(ra, m) == wave(ra, m)
            expected = bytearray()
            for i in range(n):
                v = struct.unpack_from("<I", raw, 3 + 4 * ch * i)[0]
                expected += struct.pack("<HH", v & 32767, (v >> 15) & 16383)
            assert expected == native.spectral(raw, 3, n, ch)
            values = [
                r.choice([math.inf, -math.inf, math.nan, 0.0, 0.3, r.random()])
                for _ in range(n * ch)
            ]
            ra.data = b"xxx" + struct.pack(f"<{len(values)}f", *values)
            bins = q._loudness_bin_values(ra, m)
            level = native.levels(ra.data, 3, n, ch)
            assert level == (
                None
                if not bins
                else (
                    len(bins),
                    sorted(bins)[-1],
                    sum(bins) / len(bins),
                    math.sqrt(sum(x * x for x in bins) / len(bins)),
                    sorted(bins)[math.ceil(0.95 * len(bins)) - 1],
                )
            )
    print("edge cases passed", flush=True)


if __name__ == "__main__":
    if sys.version_info[:2] != (3, 11):
        raise RuntimeError("Reference sum semantics assume Python 3.11")
    if not __debug__:
        raise RuntimeError("Keep assertions on for correctness checks")
    verify()
    seconds = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    repeats = int(sys.argv[3]) if len(sys.argv) > 3 else 2
    with tempfile.TemporaryDirectory(dir=".") as tmp:
        media = Path(tmp).resolve() / "ref.wav"
        for ch in [2, 1, 6]:
            make(media, ch, seconds)
            ref, _ = once(media, "python")
            results = {
                k: []
                for k in ("python", "two", "three", "reuse", "reuse_py", "reuse_two")
            }
            order = list(results)
            for i in range(repeats):
                for mode in order[i % len(order) :] + order[: i % len(order)]:
                    value, times = once(media, mode)
                    assert value == ref, (ch, mode)
                    results[mode].append(times)
            print(
                ch,
                {
                    key: [round(statistics.median(col), 2) for col in zip(*rows)]
                    for key, rows in results.items()
                },
                flush=True,
            )
