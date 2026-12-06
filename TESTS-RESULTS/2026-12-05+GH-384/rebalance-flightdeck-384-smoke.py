from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import json
import os
import re
import subprocess
import shlex
import threading
import time

app = Path(os.environ["FLIGHTDECK_SMOKE_BUNDLE"])
helpers = Path(os.environ["FLIGHTDECK_SMOKE_HELPERS"])
executable = app / "Contents/MacOS/Flightdeck"
assert executable.is_file()
subprocess.run(["codesign", "--verify", "--strict", app], check=True)

def wait_for_port(pid):
    for _ in range(80):
        children = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
        for child in children:
            sockets = subprocess.run(["lsof", "-nP", "-a", "-p", child, "-iTCP", "-sTCP:LISTEN", "-Fn"], capture_output=True, text=True).stdout
            match = re.search(r"n127\.0\.0\.1:(\d+)", sockets)
            if match:
                return child, int(match[1])
        time.sleep(0.15)
    raise AssertionError("No app-owned loopback child appeared")

with TemporaryDirectory(prefix="flightdeck-384-smoke-") as directory:
    root = Path(directory)
    pulse = root / "nondefault-pulse"
    subprocess.run(["git", "init", "-q", pulse], check=True)
    (pulse / "devices").mkdir()
    (pulse / "devices/fixture-mac.yaml").touch()
    cfg = root / "collector"
    cfg.mkdir()
    (cfg / "config.sh").write_text(f'sync_repo_dir="{pulse}"\ndevice_id=fixture-mac\nfleet_mode=true\n')
    clio = root / "clio.jsonl"
    now = datetime.now(timezone.utc)
    repo = "github.com/example/flightdeck-fixture"
    clio.write_text("".join(json.dumps({
        "timestamp": (now - timedelta(minutes=2-i)).isoformat(), "repo": repo,
        "session_id": f"fixture-{i}", "agent": "codex", "prompt": f"Synthetic activity {i}. See issue #384.",
    }) + "\n" for i in range(2)))
    env = {"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "FLIGHTDECK_CONNECTORS": "clio",
           "FLIGHTDECK_CLIO_JSONL": str(clio), "GIT_PULSE_CONFIG_DIR": str(cfg)}
    busy_quit = bool(os.environ.get("TEST_BUSY_QUIT"))
    if busy_quit:
        fake = root / "claude"
        fake.write_text("#!/usr/bin/python3\nimport os, time\nfrom pathlib import Path\nPath(" + repr(str(root / "haiku.pid")) + ").write_text(str(os.getpid()))\ntime.sleep(60)\n")
        fake.chmod(0o700)
        python = root / "python"
        python.write_text("#!/bin/sh\nexport PATH=" + shlex.quote(str(root)) + ':$PATH\nexec /usr/bin/python3 "$@"\n')
        python.chmod(0o700)
        env["FLIGHTDECK_PYTHON"] = str(python)
    if os.environ.get("TEST_EXTERNAL_LINK"):
        env["DYLD_INSERT_LIBRARIES"] = str(helpers / "intercept.dylib")
        env["FLIGHTDECK_SMOKE_OPEN_LOG"] = str(root / "opened")
    process = subprocess.Popen([executable], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        child, port = wait_for_port(process.pid)
        origin = f"http://127.0.0.1:{port}"
        with urlopen(origin + "/flightdeck/timeline", timeout=5) as response:
            assert response.status == 200 and "Activity timeline" in response.read().decode()
        with urlopen(origin + "/flightdeck/timeline.json", timeout=8) as response:
            timeline = json.load(response)
        assert timeline["stories"]["enabled"] and timeline["stories"]["can_generate"]
        assert timeline["snapshot"]["repos"][0]["id"] == repo
        assert len(timeline["snapshot"]["repos"][0]["lanes"]) == 2
        subprocess.run([str(helpers / "ax"), str(process.pid), "timeline"], check=True)
        if os.environ.get("TEST_EXTERNAL_LINK"):
            subprocess.run([str(helpers / "ax"), str(process.pid), "link"], check=True)
            for _ in range(25):
                if (root / "opened").is_file(): break
                time.sleep(0.1)
            assert (root / "opened").read_text().strip() == "https://github.com/example/flightdeck-fixture/issues/384"
            print("PASS external link reached the system browser dispatch seam")
        def post(name, data):
            with urlopen(Request(origin + "/flightdeck/" + name, json.dumps(data).encode(),
                                 {"Origin": origin, "Content-Type": "application/json"}), timeout=95) as response:
                return json.load(response)
        view = post("favorite", {"repo_id": repo, "starred": True})
        block, = view["blocks"]
        if busy_quit:
            def request_story():
                try:
                    post("story", {"repo_id": repo, "key": block["key"]})
                except (OSError, URLError):
                    pass
            threading.Thread(target=request_story, daemon=True).start()
            for _ in range(60):
                if (root / "haiku.pid").is_file(): break
                time.sleep(0.05)
            pid = int((root / "haiku.pid").read_text())
            process.terminate()
            process.wait(timeout=8)
            time.sleep(0.5)
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                print("PASS quitting the signed app reaped the fake Haiku child")
                raise SystemExit(0)
            else:
                os.kill(pid, 9)
                print("FAIL quitting the signed app orphaned the fake Haiku child")
                raise SystemExit(1)
        model = post("story", {"repo_id": repo, "key": block["key"]})
        record = json.loads((pulse / "devices/fixture-mac/flightdeck/stories" / (block["key"] + ".json")).read_text())
        assert record == model and record["repo_id"] == repo
        assert record["summary"] and "haiku" in record["model"] and record["generated_at"]
        assert record["sources"] == ["clio"] and record["agents"] == ["codex"]
        assert post("story", {"repo_id": repo, "key": block["key"]}) == record
        print("PASS signed bundle, loopback timeline and two fixture lanes, discovered nondefault fleet, starred repo, real synthetic Haiku, standalone record, cache hit")
        process.send_signal(2)
        process.wait(timeout=8)
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=8)
        print(process.stderr.read().strip())
    try:
        urlopen(origin, timeout=3)
    except URLError:
        print("PASS app shutdown released the loopback port")
    else:
        raise AssertionError(f"app shutdown left child {child} running")

    broken = subprocess.Popen([executable], env=env | {"FLIGHTDECK_PYTHON":str(root / "missing-python")},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        subprocess.run([str(helpers / "ax"), str(broken.pid), "unavailable"], check=True)
        assert not subprocess.run(["pgrep", "-P", str(broken.pid)], capture_output=True).stdout.strip()
    finally:
        broken.terminate()
        broken.wait(timeout=8)

    (cfg / "config.sh").write_text(f'sync_repo_dir="{pulse}"\ndevice_id=fixture-mac\nfleet_mode=false\n')
    readonly = subprocess.Popen([executable], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _, port = wait_for_port(readonly.pid)
        with urlopen(f"http://127.0.0.1:{port}/flightdeck/timeline.json", timeout=5) as response:
            assert not json.load(response)["stories"]["enabled"]
        subprocess.run([str(helpers / "ax"), str(readonly.pid), "timeline"], check=True)
        print("PASS packaged timeline still renders with Pulse writes disabled")
    finally:
        readonly.terminate()
        readonly.wait(timeout=8)

    if os.environ.get("TEST_FINDER_LAUNCH"):
        subprocess.run(["open", "-n", "-g", *sum((["--env", f"{name}={value}"] for name, value in env.items() if name not in {"HOME", "PATH"}), []), str(app)], check=True)
        finder_pid = None
        for _ in range(40):
            ps = subprocess.run(["ps", "-ax", "-o", "pid=,command="], capture_output=True, text=True, check=True).stdout
            pids = [int(pid) for line in ps.splitlines() for pid, command in [line.strip().split(None, 1)] if command == str(executable)]
            if pids:
                assert len(pids) == 1
                finder_pid = pids[0]
                break
            time.sleep(0.2)
        assert finder_pid is not None
        try:
            _, port = wait_for_port(finder_pid)
            subprocess.run([str(helpers / "ax"), str(finder_pid), "timeline"], check=True)
            print("PASS Launch Services opened the signed bundle and loaded the native timeline")
        finally:
            os.kill(finder_pid, 15)
