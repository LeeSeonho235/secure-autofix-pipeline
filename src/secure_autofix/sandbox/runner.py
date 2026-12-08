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
    def run(self, workdir: Path, command: str) -> SandboxResult: ...


REPORT_DIRNAME = ".autofix-report"
REPORT_DIR_ENV = "AUTOFIX_REPORT_DIR"
MAX_REPORT_BYTES = 5 * 1024 * 1024


def prepare_report_dir(mount: Path) -> Path:
    """실행마다 빈 리포트 폴더를 새로 만든다. 레포에 미리 넣어둔 가짜 리포트는 지운다."""
    d = mount / REPORT_DIRNAME
    if d.is_symlink() or d.is_file():
        d.unlink()
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir()
    os.chmod(d, 0o777)
    return d


def read_reports(report_dir: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not report_dir.is_dir():
        return out
    for f in sorted(report_dir.iterdir())[:20]:
        if f.is_file() and not f.is_symlink() and f.stat().st_size <= MAX_REPORT_BYTES:
            out[f.name] = f.read_text(encoding="utf-8", errors="replace")
    return out


def copy_workspace(src: Path) -> Path:
    dst = Path(tempfile.mkdtemp(prefix="autofix-sbx-")) / "workspace"
    shutil.copytree(src, dst, ignore=IGNORE)
    os.chmod(dst, 0o777)
    for root, dirs, files in os.walk(dst):
        for d in dirs:
            os.chmod(Path(root) / d, 0o777)
        for f in files:
            os.chmod(Path(root) / f, 0o666)
    return dst


class DockerSandbox:
    def __init__(self, image: str = "secure-autofix-sandbox:py312", memory: str = "512m",
                 cpus: str = "1.0", pids_limit: int = 256, timeout_s: int = 300,
                 network: str = "none", user: str = "1000:1000", docker_bin: str = "docker"):
        self.image, self.memory, self.cpus = image, memory, cpus
        self.pids_limit, self.timeout_s, self.network = pids_limit, timeout_s, network
        self.user, self.docker = user, docker_bin

    @staticmethod
    def available(docker_bin: str = "docker") -> bool:
        try:
            return subprocess.run([docker_bin, "info"], capture_output=True, timeout=15).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def build_command(self, mount: Path, command: str, name: str) -> list[str]:
        return [
            self.docker, "run", "--rm", "--name", name,
            "--network", self.network,
            "--memory", self.memory, "--memory-swap", self.memory,
            "--cpus", self.cpus, "--pids-limit", str(self.pids_limit),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--read-only", "--tmpfs", "/tmp:rw,size=256m",
            "--user", self.user,
            "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", f"{REPORT_DIR_ENV}=/workspace/{REPORT_DIRNAME}",
            "-v", f"{mount}:/workspace:rw", "-w", "/workspace",
            self.image, "sh", "-c", command,
        ]

    def run(self, workdir: Path, command: str) -> SandboxResult:
        mount = copy_workspace(Path(workdir))
        report_dir = prepare_report_dir(mount)
        name = f"autofix-{uuid.uuid4().hex[:10]}"
        t0 = time.perf_counter()
        try:
            p = subprocess.run(self.build_command(mount, command, name), capture_output=True,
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

    def run(self, workdir: Path, command: str) -> SandboxResult:
        mount = copy_workspace(Path(workdir))
        report_dir = prepare_report_dir(mount)
        t0 = time.perf_counter()
        # GITHUB_TOKEN · LLM_API_KEY 등 비밀값이 든 환경 변수를 LLM 이 만든 코드에 넘기지 않는다
        safe = ("PATH", "HOME", "LANG", "LC_ALL", "PYTHONPATH", "VIRTUAL_ENV", "TMPDIR")
        env = {k: os.environ[k] for k in safe if k in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env[REPORT_DIR_ENV] = str(report_dir)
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
