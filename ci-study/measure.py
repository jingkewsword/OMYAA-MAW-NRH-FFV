"""One-off fork comparison. Execute only against a disposable checkout."""
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys

from PIL import Image

case = sys.argv[1]
fixture = case == "fixture"
spec = "tests/e2e/ass-stacking-boundaries.spec.mjs"
source = Path("tests/helpers/serve-editor-fixture.py" if fixture else spec)
patch = Path(__file__).resolve().with_name(case + ".diff")
before, after = patch.read_text(encoding="utf8").splitlines()[1].split()[1].split("..")
report = Path("evidence").absolute()
report.mkdir(exist_ok=True)
files = ["custom-shortcuts", "editor-bundle", "editor-transactions"] if fixture else ["ass-stacking-boundaries"]
paths = [f"tests/e2e/{n}.spec.mjs" for n in files]
filter_text = "system shortcut .* can be recorded" if fixture else (
    "static single-line control|solo inline italic|exported layout slices preserve")
order = "ABBABAABABBA"  # six adjacent pairs, three in each order
status = {"case": case, "baseline": before, "candidate": after, "runs": []}
identities = {}
reference = None


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def verify(condition, message):
    if not condition:
        raise RuntimeError(message)


def write():
    (report / "summary.json").write_text(json.dumps(status, indent=2), encoding="utf8")


def samples(suite):
    for item in suite.get("specs", []):
        for test in item["tests"]:
            yield item["id"], item["file"], item["title"], test
    for child in suite.get("suites", []):
        yield from samples(child)


def outputs(path):
    data = {}
    for f in path.rglob("*"):
        if not f.name.startswith(("solo-italic-", "candidate-clock-")):
            continue
        if f.suffix not in (".png", ".ass", ".json"):
            continue
        verify(f.name not in data, "duplicate evidence")
        if f.suffix == ".png":
            with Image.open(f) as im:
                raw = str(im.size).encode() + im.convert("RGBA").tobytes()
        else:
            raw = f.read_bytes()
        data[f.name] = hashlib.sha256(raw).hexdigest()
    verify(len(data) == 91, f"expected 91 files, got {len(data)}")
    return data


def run(index, side, full):
    global reference
    name = ("full-" if full else "pair-") + str(index) + side
    verify(git("hash-object", str(source)) == before, "dirty baseline")
    output = Path("test-results") / name
    result = Path(".artifacts").absolute() / (name + ".json")
    result.parent.mkdir(exist_ok=True, parents=True)
    verify(not result.exists(), "reused report")
    try:
        if side == "B":
            subprocess.run(["git", "apply", "--unidiff-zero", str(patch)], check=True)
            verify(git("hash-object", str(source)) == after, "candidate hash mismatch")
        env = dict(os.environ, PYTHONUTF8="1", MAW_E2E_PYTHON=sys.executable,
                   MAW_TEST_PYTHON=sys.executable, PLAYWRIGHT_JSON_OUTPUT_FILE=str(result))
        cmd = [sys.executable, "scripts/run_check.py", "--timeout", ("900" if fixture else "600") if full else "240",
               "--", "node", "node_modules/@playwright/test/cli.js", "test",
               "--config=tests/config/playwright.config.mjs", "--project=chromium",
               "--workers=1", "--retries=0", "--forbid-only", "--reporter=line,json",
               "--output=" + output.as_posix()]
        cmd += paths if full else [paths[0], "-g", filter_text]
        print("START", name, flush=True)
        rc = subprocess.call(cmd, env=env)
    finally:
        if source.read_bytes() != original:
            source.write_bytes(original)
    verify(result.exists(), f"missing {name} report")
    data = json.loads(result.read_bytes())
    tests = list(samples(data))
    expected = (88 if fixture else 40) if full else (9 if fixture else 3)
    ids = [(i, f, title) for i, f, title, _ in tests]
    verify(len(tests) == expected and len(set(ids)) == expected, f"unexpected selection: {name}")
    verify(identities.setdefault(full, ids) == ids, "test identity or order changed")
    bad = []
    total = 0
    for _, file, title, t in tests:
        res = t["results"]
        if (t["expectedStatus"] != "passed" or t["status"] != "expected" or len(res) != 1
                or res[0]["retry"] != 0 or res[0]["status"] != "passed" or res[0].get("errors")):
            bad.append(file + " " + title)
        if res and (full or fixture or title != "static single-line control"):
            total += res[0]["duration"]
    stats = data["stats"]
    ok = rc == 0 and not bad and not data["errors"] and stats["expected"] == expected
    row = dict(name=name, side=side, full=full, passed=False, count=expected,
               failures=bad, test_ms=total, playwright_ms=stats["duration"])
    status["runs"].append(row)
    write()
    if not fixture and ok:
        actual = outputs(output)
        if reference is None:
            reference = actual
            (report / "render-hashes.json").write_text(json.dumps(actual, sort_keys=True), encoding="utf8")
        row["differences"] = sorted(k for k in set(actual) | set(reference)
                                    if actual.get(k) != reference.get(k))
        ok = not row["differences"]
    row["passed"] = ok
    write()
    print("OBSERVATION", json.dumps(row), flush=True)
    return ok


verify(os.getenv("GITHUB_ACTIONS") == "true" and Path.cwd().name == "source", "disposable runner only")
verify(git("rev-parse", "HEAD") == os.environ["BASE_SHA"], "wrong revision")
original = source.read_bytes()
status["head"] = os.environ["BASE_SHA"]
status["runner"] = os.environ["RUNNER_OS"]
print("BASE", status["head"], "CANDIDATE", after, flush=True)
for i, side in enumerate(order):
    if not run(i, side, False) and i >= 1:
        break
    if i == 1 and not all(r["passed"] for r in status["runs"]):
        break
paired = status["runs"][:]
if len(paired) == len(order) and all(r["passed"] for r in paired):
    a = [r["test_ms"] for r in paired if r["side"] == "A"]
    b = [r["test_ms"] for r in paired if r["side"] == "B"]
    gains = [x - y for x, y in zip(a, b)]
    status["paired"] = dict(original_ms=statistics.median(a), candidate_ms=statistics.median(b),
                            saved_ms=statistics.median(gains), faster=sum(g > 0 for g in gains),
                            percent=statistics.median(100 * g / x for g, x in zip(gains, a)))
    write()
    print("PAIRED", json.dumps(status["paired"]), flush=True)
for i, side in enumerate("AB"):
    run(i, side, True)
verify("paired" in status and all(r["passed"] for r in status["runs"]), "inspect baseline and candidate failures")
print("VERIFIED", case, len(status["runs"]), flush=True)
