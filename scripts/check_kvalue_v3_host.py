"""Offline Linux preflight on the current filesystem. No keys or paid state."""

from __future__ import annotations

import json
import shlex
import sys
import tempfile
from pathlib import Path

from kvalue_v3.ledger import Ledger, LedgerError
from kvalue_v3.openrouter import NUSD, config
from run_kvalue_v3 import ROOT, check, command, identity

from secure_autofix.sandbox import DockerSandbox

PROBE = """
import os, socket
from pathlib import Path
status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines()
              if ':' in line)
assert os.geteuid() != 0 and int(status['NoNewPrivs']) == 1
assert int(status['CapEff'], 16) == 0
assert os.statvfs('/').f_flag & os.ST_RDONLY
assert {name for _, name in socket.if_nameindex()} == {'lo'}
print('isolated')
"""


def main():
    check(sys.platform == "linux", "Linux required")
    base = ROOT.resolve()
    filesystem = command("findmnt", "-n", "-o", "FSTYPE", "-T", str(base))
    check(filesystem in ("ext4", "xfs", "btrfs") and not any(
        part.casefold().startswith("onedrive") for part in base.parts
    ), "Use a native, unsynced Linux workspace")
    sha, image = identity(True)
    with tempfile.TemporaryDirectory(dir=base) as workspace:
        # Never expose a checkpoint, code from the corpus or a key to the container.
        path = Path(workspace)
        result = DockerSandbox(image=image, timeout_s=120).run(
            path, "python -I -c " + shlex.quote(PROBE))
        check(result.passed and result.output.strip() == "isolated", "Sandbox check failed")
        db = path / "synthetic.sqlite"
        options = dict(synthetic=True, config=config(), commit=sha, image=image, budget=NUSD)
        with Ledger(db, new=True, **options) as session:
            session.pause()
            try:
                with Ledger(db, new=False, **options):
                    raise RuntimeError("Second writer acquired the lock")
            except LedgerError:
                pass
        with Ledger(db, new=False, inspect=True, **options) as snapshot:
            check(snapshot.summary()["pause_reason"] == "manual", "Lost pause")
        with Ledger(db, new=False, **options) as resumed:
            check(not resumed.paused and resumed.summary()["api_requests"] == 0, "Cannot resume")
    print(json.dumps({"synthetic": True, "commit": sha, "image": image, "filesystem": filesystem,
                      "sandbox_isolated": True, "lock_exclusive": True, "sqlite_reopened": True,
                      "manual_pause_resumed": True, "api_requests": 0}))


if __name__ == "__main__":
    main()
