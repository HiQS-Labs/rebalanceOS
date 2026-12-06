PYTHONDONTWRITEBYTECODE=1 python3 - <<'PROBE'
import os, signal, subprocess, sys, time
from pathlib import Path
root = Path.cwd().resolve()
scratch = root / '.relay-scratch' / 'busy-quit'
scratch.mkdir(parents=True, exist_ok=True)
pidfile = scratch / 'cli.pid'
pidfile.unlink(missing_ok=True)
fake = scratch / 'fake-claude'
fake.write_text('#!' + sys.executable + '\nimport os,time\nfrom pathlib import Path\n'
                + 'Path(' + repr(str(pidfile)) + ').write_text(str(os.getpid()))\ntime.sleep(60)\n')
fake.chmod(0o700)
worker = scratch / 'worker.py'
worker.write_text('from flightdeck.stories import StoryStore\nfrom pathlib import Path\n'
                  + 's=StoryStore(None, "")\ns.devices=Path(' + repr(str(scratch)) + ')\n'
                  + 's.claude=' + repr(str(fake)) + '\ns.generate({"key":"a"*64}, [])\n')
env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
           PYTHONPATH=str(root/'macOS/Apps/Flightdeck/Runtime/src') + os.pathsep + str(root/'src'))
p = subprocess.Popen([sys.executable, str(worker)], cwd=scratch, env=env)
cli = None
try:
    for _ in range(100):
        if pidfile.exists():
            cli = int(pidfile.read_text())
            break
        if p.poll() is not None:
            raise RuntimeError('generation worker exited before fake CLI started')
        time.sleep(.05)
    if cli is None:
        raise RuntimeError('fake CLI did not start')
    p.terminate()
    p.wait(timeout=5)
    time.sleep(1)
    try:
        os.kill(cli, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    print('backend_exit=', p.returncode, 'generation_child_survived=', alive)
    raise SystemExit(1 if alive else 0)
finally:
    if p.poll() is None:
        p.kill()
        p.wait()
    if cli is not None:
        try:
            os.kill(cli, signal.SIGKILL)
        except ProcessLookupError:
            pass
PROBE
