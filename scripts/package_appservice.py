"""Build the zip package deployed to the AzBrief App Service web app.

The archive holds the control-plane code (``src/``), the Linux startup script, the triggered
WebJob under ``App_Data/jobs/triggered`` and, with ``--vendor-dependencies``, the Linux wheels of
``requirements.txt`` under ``.python_packages/lib/site-packages``. Vendoring replaces the Oryx
build on purpose: Oryx serves a Python app from an extracted copy in ``/tmp/<uid>`` instead of
``/home/site/wwwroot``, where the WebJob runs, and its build outlives the front-end timeout.
``.sh`` files are written with LF endings and the execute bit because a package zipped on Windows
would otherwise carry neither, and Kudu refuses to start a WebJob script it cannot execute.

    python -m scripts.package_appservice --output dist/azbrief-appservice.zip
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

REPO_ROOT = Path(__file__).resolve().parent.parent
ASSET_ROOT = REPO_ROOT / "infra" / "appservice"
WEBJOB_NAME = "azbrief-digest-dispatcher"
DEFAULT_DISPATCHER_SCHEDULE = "0 */5 * * * *"
DEFAULT_PYTHON_VERSION = "3.12"
VENDOR_DIR = ".python_packages/lib/site-packages"
_LINUX_PLATFORMS = (
    "manylinux_2_28_x86_64",
    "manylinux_2_17_x86_64",
    "manylinux2014_x86_64",
    "linux_x86_64",
)

_EXCLUDED_DIR_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache"}
_EXCLUDED_SUFFIXES = {".pyc", ".pyo"}
_NCRONTAB_RE = re.compile(r"^\S+( \S+){5}$")

_FILE_MODE = 0o644
_EXECUTABLE_MODE = 0o755
_BASE_EPOCH = datetime(2021, 1, 1, 0, 0, 0)
# Five-year window in 2-second ticks (ZIP DOS timestamps have 2-second granularity).
# Deriving mtime from content SHA-256 keeps builds 100% deterministic while ensuring
# KuduSync (which compares size + mtime, not content hashes) never skips same-length edits.
_MTIME_TICKS = (365 * 5 * 86400) // 2


def _content_date_time(content: bytes) -> tuple[int, int, int, int, int, int]:
    digest = hashlib.sha256(content).digest()
    tick = int.from_bytes(digest[:8], "big") % _MTIME_TICKS
    stamp = _BASE_EPOCH + timedelta(seconds=tick * 2)
    return (stamp.year, stamp.month, stamp.day, stamp.hour, stamp.minute, stamp.second)


def _iter_files(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative_parts = path.relative_to(root).parts
        if any(part in _EXCLUDED_DIR_NAMES for part in relative_parts):
            continue
        if path.suffix in _EXCLUDED_SUFFIXES:
            continue
        yield path


def _normalize_text(path: Path, data: bytes) -> bytes:
    if path.suffix == ".sh":
        return data.replace(b"\r\n", b"\n")
    return data


def collect_entries(dispatcher_schedule: str = DEFAULT_DISPATCHER_SCHEDULE) -> dict[str, bytes]:
    """Return the package as ``{archive path: content}``.

    Args:
        dispatcher_schedule: Six-field NCRONTAB expression written to ``settings.job``.

    Raises:
        ValueError: When the schedule is not a six-field NCRONTAB expression.
    """
    if not _NCRONTAB_RE.fullmatch(dispatcher_schedule.strip()):
        raise ValueError("dispatcher schedule must be a six-field NCRONTAB expression")

    entries: dict[str, bytes] = {}
    for path in _iter_files(REPO_ROOT / "src"):
        entries[path.relative_to(REPO_ROOT).as_posix()] = path.read_bytes()
    entries["requirements.txt"] = (REPO_ROOT / "requirements.txt").read_bytes()
    entries["startup.sh"] = _normalize_text(
        Path("startup.sh"), (ASSET_ROOT / "startup.sh").read_bytes()
    )

    job_source = ASSET_ROOT / "webjobs" / "triggered" / WEBJOB_NAME
    job_target = f"App_Data/jobs/triggered/{WEBJOB_NAME}"
    for path in _iter_files(job_source):
        entries[f"{job_target}/{path.name}"] = _normalize_text(path, path.read_bytes())

    settings = json.loads(entries[f"{job_target}/settings.job"])
    settings["schedule"] = dispatcher_schedule.strip()
    entries[f"{job_target}/settings.job"] = (json.dumps(settings, indent=2) + "\n").encode("utf-8")
    return entries


# pip evaluates environment markers for the HOST, so a Windows packager would resolve
# `pywin32; sys_platform == "win32"` (which has no Linux wheel) and fail. This runner makes pip
# evaluate every marker as the Linux target before it resolves.
_PIP_AS_LINUX = """
import sys
from pip._vendor.packaging import markers
version = sys.argv[1]
full = version + ".0"

def linux_environment(*args, **kwargs):
    return {
        "implementation_name": "cpython",
        "implementation_version": full,
        "os_name": "posix",
        "platform_machine": "x86_64",
        "platform_python_implementation": "CPython",
        "platform_release": "",
        "platform_system": "Linux",
        "platform_version": "",
        "python_full_version": full,
        "python_version": version,
        "sys_platform": "linux",
    }

markers.default_environment = linux_environment
from pip._internal.cli.main import main
sys.exit(main(sys.argv[2:]))
"""


def vendor_dependencies(target: Path, python_version: str = DEFAULT_PYTHON_VERSION) -> None:
    """Install the Linux wheels of ``requirements.txt`` into ``target``.

    Binary wheels only: a source build on the packaging host would produce the wrong platform.

    Raises:
        RuntimeError: When a dependency has no Linux wheel for the target Python.
    """
    arguments = [
        "install",
        "--target",
        str(target),
        "--implementation",
        "cp",
        "--python-version",
        python_version,
        "--only-binary",
        ":all:",
        "--no-compile",
        "--disable-pip-version-check",
        "-r",
        str(REPO_ROOT / "requirements.txt"),
    ]
    for platform in _LINUX_PLATFORMS:
        arguments += ["--platform", platform]
    result = subprocess.run(
        [sys.executable, "-c", _PIP_AS_LINUX, python_version, *arguments],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"pip could not vendor the Linux wheels:\n{result.stdout[-1500:]}\n{result.stderr[-1500:]}"
        )
    # Launchers for the packaging host: of no use on Linux, and different in every build. The
    # packages record the hash of theirs.
    shutil.rmtree(target / "bin", ignore_errors=True)
    for record in target.glob("*.dist-info/RECORD"):
        lines = record.read_bytes().splitlines(keepends=True)
        record.write_bytes(b"".join(line for line in lines if not line.startswith(b"../../bin/")))


def build_package(
    output: Path,
    dispatcher_schedule: str = DEFAULT_DISPATCHER_SCHEDULE,
    vendor: bool = False,
    python_version: str = DEFAULT_PYTHON_VERSION,
) -> str:
    """Write the zip package and return its SHA-256 digest."""
    entries = collect_entries(dispatcher_schedule)
    if vendor:
        workdir = Path(tempfile.mkdtemp(prefix="azbrief-vendor-"))
        try:
            vendor_dependencies(workdir, python_version)
            for path in _iter_files(workdir):
                entries[f"{VENDOR_DIR}/{path.relative_to(workdir).as_posix()}"] = path.read_bytes()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(entries):
            payload = entries[name]
            info = zipfile.ZipInfo(name, date_time=_content_date_time(payload))
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = _EXECUTABLE_MODE if name.endswith(".sh") else _FILE_MODE
            # create_system=3 (Unix) makes unzip honor the permission bits below.
            info.create_system = 3
            info.external_attr = (0o100000 | mode) << 16
            archive.writestr(info, payload)
    return hashlib.sha256(output.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--output", type=Path, default=REPO_ROOT / "dist" / "azbrief-appservice.zip"
    )
    parser.add_argument("--dispatcher-schedule", default=DEFAULT_DISPATCHER_SCHEDULE)
    parser.add_argument("--vendor-dependencies", action="store_true")
    parser.add_argument("--python-version", default=DEFAULT_PYTHON_VERSION)
    args = parser.parse_args(argv)
    try:
        digest = build_package(
            args.output, args.dispatcher_schedule, args.vendor_dependencies, args.python_version
        )
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"{args.output} sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
