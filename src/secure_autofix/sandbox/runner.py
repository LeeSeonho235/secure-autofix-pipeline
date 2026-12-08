"""격리 실행 환경.

DockerSandbox
  - 작업 디렉터리를 임시 폴더로 복사한 뒤 컨테이너에 마운트 → 원본 레포는 절대 변경되지 않음
  - --network none        : 패치된 코드가 외부로 데이터를 보내거나 받지 못함
  - --cap-drop ALL, no-new-privileges, 비루트 사용자
  - 메모리 / CPU / 프로세스 수 / 실행 시간 제한
LocalSandbox
  - Docker 가 없는 개발 환경용. 격리가 없으므로 운영에서 쓰지 말 것.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

IGNORE = shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".venv", "venv",
                                "node_modules", ".mypy_cache", ".ruff_cache", "*.pyc")


@dataclass
class SandboxResult:
    passed: bool
    exit_code: int
    output: str
    duration_s: float
    timed_out: bool = False
    backend: str = "docker"
    reports: dict[str, str] = field(default_factory=dict)  # 리포트 폴더에서 읽은 파일 (이름 → 내용)

    def tail(self, n_chars: int = 6000) -> str:
        return self.output if len(self.output) <= n_chars else "...(앞부분 생략)...\n" + self.output[-n_chars:]


class Sandbox(Protocol):
    def run(self, workdir: Path, command: str, canary: str | None = None) -> SandboxResult: ...


REPORT_DIRNAME = ".autofix-report"
REPORT_DIR_ENV = "AUTOFIX_REPORT_DIR"
CANARY_ENV = "AUTOFIX_CANARY_PLUGIN"
MAX_REPORT_BYTES = 5 * 1024 * 1024


def prepare_report_dir(mount: Path, owner: tuple[int, int] | None = None) -> Path:
    """실행마다 빈 리포트 폴더를 새로 만든다. 레포에 미리 넣어둔 가짜 리포트는 지운다."""
    d = mount / REPORT_DIRNAME
    if d.is_symlink() or d.is_file():
        d.unlink()
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(mode=0o755)
    if owner is not None:
        os.chown(d, *owner)
    return d


_CANARY_PLUGIN = """import pathlib

import pytest

_FILE = pathlib.Path(__file__).with_name("test_{hex}.py")


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(session, config, items):
    # 사용자의 수집 범위 · -k 필터는 그대로 두고, 맨 마지막에 이 테스트만 덧붙인다
    items.extend(pytest.Module.from_parent(session, path=_FILE).collect())
"""


def write_canary(mount: Path, canary: str | None, owner: tuple[int, int] | None = None) -> str | None:
    """샌드박스 복사본에만 '반드시 실패하는 테스트' 를 pytest 플러그인으로 넣는다. 반환: 폴더 상대 경로.

    - 테스트 파일을 명령 인자로 넘기면 pytest 가 그 파일만 수집하므로, -p 플러그인이 수집 끝에 덧붙인다.
    - 이름은 매번 무작위(test_<hex>)이고 'canary' 같은 단어를 넣지 않는다.
    - 원본 레포 · LLM 프롬프트 · diff 에는 나타나지 않는다 (에이전트가 출력에서 지운다).
    """
    if not canary:
        return None
    d = mount / f".t{canary}"
    d.mkdir(mode=0o755)
    (d / f"test_{canary}.py").write_text(f"def test_{canary}():\n    assert 0\n", encoding="utf-8")
    (d / f"p{canary}.py").write_text(_CANARY_PLUGIN.replace("{hex}", canary), encoding="utf-8")
    if owner is not None:
        for f in (d, *d.iterdir()):
            os.chown(f, *owner)
    return d.name


def read_reports(report_dir: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not report_dir.is_dir():
        return out
    for f in sorted(report_dir.iterdir())[:20]:
        if f.is_file() and not f.is_symlink() and f.stat().st_size <= MAX_REPORT_BYTES:
            out[f.name] = f.read_text(encoding="utf-8", errors="replace")
    return out


SANDBOX_UID = 1000


def copy_workspace(src: Path, owner: tuple[int, int] | None = None) -> Path:
    """작업 폴더를 임시 위치로 복사한다.

    - 상위 임시 폴더는 0o700 (mkdtemp 기본) → 같은 러너의 다른 사용자는 들어올 수 없다
    - 원래 권한 비트를 유지한다 (./gradlew, ./run_tests.sh 의 실행 비트 보존). 누구나 쓰기(o+w)는 주지 않는다
    - owner 를 주면(호스트가 root 일 때) 컨테이너 사용자에게 소유권을 넘겨 쓰기 권한을 준다
    """
    dst = Path(tempfile.mkdtemp(prefix="autofix-sbx-")) / "workspace"
    shutil.copytree(src, dst, ignore=IGNORE, symlinks=True)
    if owner is not None:
        for root, dirs, files in os.walk(dst):
            for name in [*dirs, *files]:
                os.lchown(Path(root) / name, *owner)
        os.chown(dst, *owner)
    return dst


class DockerSandbox:
    """user 를 지정하지 않으면:
    - 호스트가 일반 사용자 → 컨테이너도 같은 uid:gid 로 실행 (권한 변경 없이 복사본에 쓸 수 있음)
    - 호스트가 root → 컨테이너는 uid 1000 으로 실행하고 복사본 소유권을 1000 에게 넘김 (컨테이너를 root 로 돌리지 않음)

    선택 하드닝: runtime="runsc"(gVisor), seccomp_profile=<json 경로>, ulimit_nofile, ulimit_fsize(블록 수)
    """

    def __init__(self, image: str = "secure-autofix-sandbox:py312", memory: str = "512m",
                 cpus: str = "1.0", pids_limit: int = 256, timeout_s: int = 300,
                 network: str = "none", user: str | None = None, docker_bin: str = "docker",
                 runtime: str | None = None, seccomp_profile: str | None = None,
                 ulimit_nofile: int | None = 1024, ulimit_fsize: int | None = None):
        self.image, self.memory, self.cpus = image, memory, cpus
        self.pids_limit, self.timeout_s, self.network = pids_limit, timeout_s, network
        self.docker = docker_bin
        self.runtime, self.seccomp_profile = runtime, seccomp_profile
        self.ulimit_nofile, self.ulimit_fsize = ulimit_nofile, ulimit_fsize
        self._owner: tuple[int, int] | None = None
        if user is not None:
            self.user = user
        elif os.getuid() == 0:
            self.user = f"{SANDBOX_UID}:{SANDBOX_UID}"
            self._owner = (SANDBOX_UID, SANDBOX_UID)
        else:
            self.user = f"{os.getuid()}:{os.getgid()}"

    @staticmethod
    def available(docker_bin: str = "docker") -> bool:
        try:
            return subprocess.run([docker_bin, "info"], capture_output=True, timeout=15).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def _hardening(self) -> list[str]:
        opts: list[str] = []
        if self.runtime:
            opts += ["--runtime", self.runtime]
        if self.seccomp_profile:
            opts += ["--security-opt", f"seccomp={self.seccomp_profile}"]
        if self.ulimit_nofile:
            opts += ["--ulimit", f"nofile={self.ulimit_nofile}:{self.ulimit_nofile}"]
        if self.ulimit_fsize:
            opts += ["--ulimit", f"fsize={self.ulimit_fsize}:{self.ulimit_fsize}"]
        return opts

    def build_command(self, mount: Path, command: str, name: str, canary_rel: str | None = None) -> list[str]:
        canary_env = (["-e", f"{CANARY_ENV}=p{canary_rel[2:]}", "-e", f"PYTHONPATH=/workspace/{canary_rel}"]
                      if canary_rel else [])
        return [
            self.docker, "run", "--rm", "--name", name, *self._hardening(),
            "--network", self.network,
            "--memory", self.memory, "--memory-swap", self.memory,
            "--cpus", self.cpus, "--pids-limit", str(self.pids_limit),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp:rw,size=256m",
            "--user", self.user,
            "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", f"{REPORT_DIR_ENV}=/workspace/{REPORT_DIRNAME}", *canary_env,
            "-v", f"{mount}:/workspace:rw", "-w", "/workspace",
            self.image, "sh", "-c", command,
        ]

    def run(self, workdir: Path, command: str, canary: str | None = None) -> SandboxResult:
        mount = copy_workspace(Path(workdir), owner=self._owner)
        report_dir = prepare_report_dir(mount, owner=self._owner)
        canary_rel = write_canary(mount, canary, owner=self._owner)
        name = f"autofix-{uuid.uuid4().hex[:10]}"
        t0 = time.perf_counter()
        try:
            p = subprocess.run(self.build_command(mount, command, name, canary_rel), capture_output=True,
                               text=True, timeout=self.timeout_s)
            out = p.stdout + p.stderr
            return SandboxResult(p.returncode == 0, p.returncode, out, time.perf_counter() - t0,
                                 reports=read_reports(report_dir))
        except subprocess.TimeoutExpired as e:
            subprocess.run([self.docker, "kill", name], capture_output=True)
            out = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            return SandboxResult(False, -1, out + f"\n[sandbox] {self.timeout_s}s 시간 초과",
                                 time.perf_counter() - t0, timed_out=True)
        finally:
            shutil.rmtree(mount.parent, ignore_errors=True)


class LocalSandbox:
    """격리 없음 — 테스트/개발 전용."""

    def __init__(self, timeout_s: int = 300):
        self.timeout_s = timeout_s

    def run(self, workdir: Path, command: str, canary: str | None = None) -> SandboxResult:
        mount = copy_workspace(Path(workdir))
        report_dir = prepare_report_dir(mount)
        canary_rel = write_canary(mount, canary)
        t0 = time.perf_counter()
        # GITHUB_TOKEN · LLM_API_KEY 등 비밀값이 든 환경 변수를 LLM 이 만든 코드에 넘기지 않는다
        safe = ("PATH", "HOME", "LANG", "LC_ALL", "PYTHONPATH", "VIRTUAL_ENV", "TMPDIR")
        env = {k: os.environ[k] for k in safe if k in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env[REPORT_DIR_ENV] = str(report_dir)
        if canary_rel:
            env[CANARY_ENV] = f"p{canary_rel[2:]}"
            env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(mount / canary_rel), env.get("PYTHONPATH")]))
        try:
            p = subprocess.run(command, shell=True, cwd=mount, capture_output=True, text=True,
                               timeout=self.timeout_s, env=env)
            return SandboxResult(p.returncode == 0, p.returncode, p.stdout + p.stderr,
                                 time.perf_counter() - t0, backend="local", reports=read_reports(report_dir))
        except subprocess.TimeoutExpired:
            return SandboxResult(False, -1, "[sandbox] 시간 초과", time.perf_counter() - t0,
                                 timed_out=True, backend="local")
        finally:
            shutil.rmtree(mount.parent, ignore_errors=True)


def build_sandbox(kind: str, **kwargs) -> Sandbox:
    if kind == "docker":
        return DockerSandbox(**kwargs)
    if kind == "local":
        return LocalSandbox(timeout_s=kwargs.get("timeout_s", 300))
    if kind == "auto":
        if DockerSandbox.available():
            return DockerSandbox(**kwargs)
        if os.getenv("CI"):
            raise RuntimeError("CI 에서는 격리 없는 LocalSandbox 로 폴백하지 않습니다 (Docker 필요)")
        logging.getLogger(__name__).warning("Docker 없음 → 격리 없는 LocalSandbox 로 실행합니다 (개발용)")
        return LocalSandbox(timeout_s=kwargs.get("timeout_s", 300))
    raise ValueError(f"알 수 없는 샌드박스: {kind}")
