"""No cloud, IO or media processing. Count exact work for the same operations."""

import sys
import time
import statistics
import json
import copy
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from maw.project_tracks import make_project, get_main_track
from maw.project import normalize_project
from maw import postprocess_io as po, project_io as io
from maw.postprocess_translation import attach_translation_project, translation_key


def main():
    data = make_project(
        [
            {
                "id": f"c{i}",
                "text": f"line{i}",
                "start": 1000 * i,
                "end": 1000 * i + 999,
                "items": [
                    {"text": f"line{i}", "start": i * 1000, "end": i * 1000 + 999}
                ],
            }
            for i in range(300)
        ]
    )
    data["vendor"] = {"_dirty": 123, "other": ["test"]}
    saved = {}
    po._atomic_write = lambda path, s: saved.update({path.suffix: s})

    def run():
        po.write_artifacts(
            data,
            source_project_path=Path("test.mosp"),
            source_srt_path=None,
            operation="ai_cleanup",
            write_project=True,
            write_srt=True,
        )

    def old(project, **kwargs):
        enriched = io.enrich_project_media_metadata(normalize_project(dict(project)))
        canonical = normalize_project(io.strip_inline_caches(enriched))
        return (
            json.dumps(
                {"schema": canonical["schema"], **canonical},
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )

    orig = io.serialize_normalized_mosp
    counts = Counter()

    def capture(frame, event, arg):
        if event == "call" and frame.f_code.co_name in (
            "validate_project",
            "normalize_project",
            "strip_inline_caches",
            "write_artifacts",
        ):
            counts[frame.f_code.co_name] += 1

    pristine = json.dumps(data)
    for fn in (old, orig):
        io.serialize_normalized_mosp = fn
        counts.clear()
        sys.setprofile(capture)
        run()
        sys.setprofile(None)
        print("writer", fn.__name__, dict(counts))
        if fn == old:
            baseline = dict(saved)
        else:
            assert saved == baseline
        assert json.dumps(data) == pristine
    translation = copy.deepcopy(data)
    for i, s in enumerate(get_main_track(translation)["segments"]):
        s.pop("items")
        s["text"] = f"译文{i}"
    combined = attach_translation_project(data, translation, target="zh")

    def compose():
        return attach_translation_project(data, translation, target="zh")

    def reuse():
        key = translation_key(data, translation, "zh")
        return combined if key == translation_key(data, translation, "zh") else None

    assert compose() == reuse()
    for mode, func in [("write", run), ("compose", compose), ("reuse", reuse)]:
        times = []
        for _ in range(5):
            t = time.perf_counter()
            func()
            times.append(round((time.perf_counter() - t) * 1000, 2))
        print(mode, times, "median", statistics.median(times))
    print("full JSON + SRT + composition matches, input unchanged")


if __name__ == "__main__":
    main()
