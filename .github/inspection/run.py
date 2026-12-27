"""Manual suite. Run from the target checkout. Verify receipts from the driver checkout."""

from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from xml.etree import ElementTree

sys.path.insert(0, str(Path.cwd()))
from scripts import browser_results  # noqa: E402

SHARDS = 8
OUT = Path(".artifacts/inspection")
HEAD = os.environ["EXPECTED_HEAD"]
# 1.x predates the 2.0 automated-only selector and does not test website/dist.
LEGACY = Path("scripts/ci_full_plan.py").is_file() and not Path("scripts/local_test_impact.py").is_file()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def say(line):
    print(line, flush=True)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            print(line, file=f)


def run(command, *, report=None, limit=1800):
    env = dict(os.environ, MAW_TEST_PYTHON=sys.executable, MAW_E2E_PYTHON=sys.executable)
    if report:
        env["PLAYWRIGHT_JSON_OUTPUT_FILE"] = str((OUT / report).resolve())
    return subprocess.call([sys.executable, "scripts/run_check.py", "--timeout", str(limit), "--", *command], env=env)


def python_suite():
    code = run([sys.executable, "scripts/run_tests.py", *([] if LEGACY else ["--automated"]), "--required",
                "--report", OUT / "python.json", "--full-log", OUT / "python.log"])
    report = read(OUT / "python.json")
    count = report["run"]
    say(f"Python 运行 {count}，跳过 {len(report['skips'])}，另列人工输入 {len(report.get('excluded', []))}。")
    if not count or count != len(report["selected_ids"]) or report["exit_code"]:
        return 1
    return code


def node_suite():
    files = sorted(Path("tests").glob("*.mjs"))
    if not files:
        raise ValueError("No Node test files")
    code = run(["node", "--test", "--test-concurrency=2", "--test-reporter=spec",
                "--test-reporter-destination=stdout", "--test-reporter=junit",
                f"--test-reporter-destination={OUT / 'node.xml'}", *files])
    xml = ElementTree.parse(OUT / "node.xml")
    cases = xml.findall(".//testcase")
    skips = len(xml.findall(".//skipped"))
    say(f"Node 文件 {len(files)}，用例 {len(cases)}，跳过 {skips}。")
    if not cases or skips or xml.findall(".//failure") or xml.findall(".//error"):
        return 1
    return code


def prepare_site(listed):
    from scripts.local_test_impact import select_packs

    paths = sorted({f"tests/e2e/{file}" for file, _, _ in browser_results.collection(listed)})
    if "website" not in select_packs(paths)["packs"]:
        return 0
    pnpm = shutil.which("pnpm.cmd" if os.name == "nt" else "pnpm")
    if not pnpm:
        raise RuntimeError("pnpm unavailable")
    say("本片包含官网测试，生成预览站点。")
    for command in ([pnpm, "--dir", "website", "install", "--frozen-lockfile"],
                    ["node", "website/scripts/sync-maw-docs.mjs"],
                    [sys.executable, "scripts/build_release_site.py", "--preview"],
                    [pnpm, "--dir", "website", "run", "build"]):
        if run(command, limit=300):
            say("官网准备失败。请先核对该步骤，再判断依赖站点的测试结果。")
            return 1
    return 0


def chromium(index):
    base = ["node", "node_modules/@playwright/test/cli.js", "test", "--config=tests/config/playwright.config.mjs",
            "--project=chromium", "--workers=2", "--retries=0", "--forbid-only", "--reporter=line,json"]
    if index == 1 and run([*base, "--list"], report="full.json", limit=180):
        return 1
    command = [*base, f"--shard={index}/{SHARDS}"]
    if run([*command, "--list"], report="list.json", limit=180):
        return 1
    listed = read(OUT / "list.json")
    site_code = 0 if LEGACY else prepare_site(listed)
    code = run(command, report="actual.json", limit=2100)
    actual = read(OUT / "actual.json")
    cases = browser_results.collection(actual)
    counts = Counter(r["status"] for test in cases.values() for r in test["results"])
    say(f"Chromium {index}/{SHARDS}，{len(cases)} 项，{dict(counts)}。")
    for (file, title, _), test in cases.items():
        if test["status"] != "expected":
            print(file, *title, test["status"])
    browser_results.validate(listed, actual, index, SHARDS)
    return code or site_code


def inspect(layer):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if head != HEAD:
        raise ValueError(f"Checkout mismatch: {head}")
    OUT.mkdir(parents=True, exist_ok=True)
    say(f"### {layer} · " + head[:9])
    code = 1
    try:
        if layer == "python":
            code = python_suite()
        elif layer == "node":
            code = node_suite()
        else:
            code = chromium(int(layer.removeprefix("browser-")))
    finally:
        receipt = {"head": head, "layer": layer, "os": os.environ["RUNNER_OS"], "exit": code}
        (OUT / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    return code


def python_coverage(report):
    ids = set(report["selected_ids"])
    skips = {skip["id"] for skip in report["skips"]}
    if not ids or len(ids) != len(report["selected_ids"]) or report["run"] != len(ids) or not skips <= ids:
        raise ValueError("Python discovery and actual test identities disagree")
    if report["exit_code"] or any(s["platform_not_applicable"] is not True for s in report["skips"]):
        raise ValueError("Python required checks failed or a skip was not an OS guard")
    if any(report[key] for key in ("failures", "errors", "expected_failures", "unexpected_successes")):
        raise ValueError("Python tests did not all pass")
    return ids, skips


def verify():
    problems = []
    python = []
    for os_name, runner in (("ubuntu-latest", "Linux"), ("windows-latest", "Windows")):
        full, lists = None, []
        for layer in ("python", "node", *(f"browser-{i}" for i in range(1, SHARDS + 1))):
            folder = Path("evidence", f"inspection-{os_name}-{layer}", "inspection")
            try:
                if layer.startswith("browser-"):
                    if layer == "browser-1":
                        full = read(folder / "full.json")
                    lists.append(read(folder / "list.json"))
                    index = int(layer.removeprefix("browser-"))
                    browser_results.validate(lists[-1], read(folder / "actual.json"), index, SHARDS)
                receipt = read(folder / "receipt.json")
                if receipt != {"head": HEAD, "layer": layer, "os": runner, "exit": 0}:
                    problems.append(f"{runner} {layer}: tests failed or wrong receipt")
                elif layer == "python":
                    python.append(python_coverage(read(folder / "python.json")))
            except (OSError, KeyError, TypeError, ValueError) as error:
                problems.append(f"{runner} {layer}: {error}")
        try:
            browser_results.validate_shard_partition(full, lists, SHARDS)
            say(f"- {runner} Chromium 的 {SHARDS} 片与完整发现一致，共 {len(browser_results.collection(full))} 项。")
        except (KeyError, TypeError, ValueError) as error:
            problems.append(f"{runner} browser discovery: {error}")
    if len(python) == 2:
        (linux, on_linux), (windows, on_windows) = python
        if linux != windows:
            problems.append(f"Python discovery differs across OS: {len(linux ^ windows)} IDs")
        missing = on_linux & on_windows
        if missing:
            problems.append(f"Python skipped on both systems: {sorted(missing)}")
        if not missing and linux == windows:
            say(f"- Python 两端发现一致，{len(linux)} 项自动用例各至少通过一次。")
    for problem in problems:
        say("- " + problem)
    return int(bool(problems) or os.environ["INSPECTION_RESULT"] != "success")


if __name__ == "__main__":
    raise SystemExit(verify() if sys.argv[1] == "verify" else inspect(sys.argv[1]))
