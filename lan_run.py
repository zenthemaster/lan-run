#!/usr/bin/env python3
"""Run a job on whichever of your computers has the most free memory.

  python lan_run.py status
  python lan_run.py run --need 2 --in project --get report.txt -- "cd project && make test"

How a run works:
  1. Ask every computer in hosts.json for its free memory and disk, over ssh.
  2. Pick the one with the most room. If none has room, wait and ask again.
  3. Copy each --in file or folder into a new job folder there.
  4. Run the command with bash inside that folder.
  5. Copy the --get results back, or every new file if you name none.
  6. Delete the job folder, unless the job failed or you passed --keep.

The exit code is the exit code of the job. Names in hosts.json are ssh host names, so
put addresses and users in ~/.ssh/config. Only use computers you trust with your files.
"""

import argparse
import base64
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SSH = ["-o", "ConnectTimeout=5", "-o", "BatchMode=yes"]
MIN_DISK_GB = 5
JOBS = "lan-run-jobs"  # in the home folder of each computer
GIT_BASH = r"C:\Program Files\Git\bin\bash.exe"


def powershell(script):
    """Encoded, so the command works whether the ssh shell is cmd or PowerShell."""
    script = "$ProgressPreference='SilentlyContinue'; " + script
    return "powershell -NoProfile -EncodedCommand " + base64.b64encode(script.encode("utf-16-le")).decode()


# Each probe prints: free memory in KB, free disk in KB.
PROBE = {
    "linux": "awk '/MemAvailable/ {print $2}' /proc/meminfo; df -Pk ~ | awk 'END {print $4}'",
    "mac": "vm_stat | awk '/page size/ {p=$8} /Pages (free|inactive|speculative)/ {n+=$NF} "
    "END {printf \"%d\\n\", n*p/1024}'; df -Pk ~ | awk 'END {print $4}'",
    "windows": powershell(
        "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory; [long]((Get-PSDrive C).Free/1KB)"
    ),
}


def say(text):
    print(f"lan-run: {text}", file=sys.stderr, flush=True)


def ssh(host, command, capture=True, timeout=30):
    return subprocess.run(["ssh", *SSH, host, command], capture_output=capture, text=True, timeout=timeout)


def probe(host, info):
    """Free (memory, disk) in GB, or None when the computer does not answer."""
    try:
        memory, disk = ssh(host, PROBE[info["os"]]).stdout.split()[:2]
        return int(memory) / 1024**2, int(disk) / 1024**2
    except (ValueError, subprocess.TimeoutExpired):
        return None


def probe_all(hosts):
    with ThreadPoolExecutor(len(hosts)) as pool:
        return dict(zip(hosts, pool.map(probe, hosts, hosts.values()), strict=True))


def choose(hosts, free, need, only=None):
    """The host with the most memory left after the job, or None."""
    room = {}
    for name, info in hosts.items():
        if free[name] is None or (only and name != only) or need > info["max_need_gb"]:
            continue
        memory, disk = free[name]
        left = memory - info["reserve_gb"] - need
        if left >= 0 and disk >= MIN_DISK_GB:
            room[name] = left
    return max(room, key=room.get) if room else None


def show(free):
    return "\n".join(
        f"{name:16}" + (f"{f[0]:6.1f} GB memory free {f[1]:8.0f} GB disk free" if f else "  no answer")
        for name, f in free.items()
    )


def remote(info, verb, folder):
    """The command that makes, lists, runs or removes a job folder."""
    if info["os"] == "windows":
        win = folder.replace("/", "\\")
        command = {
            "make": f"New-Item -ItemType Directory -Force '{win}' | Out-Null",
            "list": f"Get-ChildItem -Force -Name '{win}'",
            "run": f"& '{info.get('bash', GIT_BASH)}' '{folder}/job.sh'; exit $LASTEXITCODE",
            "remove": f"Remove-Item -Recurse -Force '{win}'",
        }[verb]
        return powershell(command)
    awake = "caffeinate -i " if info["os"] == "mac" else ""  # a Mac may sleep during a long job
    return {
        "make": f"mkdir -p {folder}",
        "list": f"ls -1A {folder}",
        "run": f"{awake}bash -l {folder}/job.sh",
        "remove": f"rm -rf {folder}",
    }[verb]


def run(hosts, a):
    unknown = [p for p in a.inputs if not os.path.exists(p)]
    if unknown:
        sys.exit(f"lan-run: not found: {', '.join(unknown)}")
    if a.host and a.host not in hosts:
        sys.exit(f"lan-run: {a.host} is not in the hosts file")
    if not any(a.need <= i["max_need_gb"] for n, i in hosts.items() if a.host in (None, n)):
        sys.exit(f"lan-run: no computer accepts a job of {a.need} GB (see max_need_gb)")

    deadline = time.time() + a.wait_min * 60
    while True:
        free = probe_all(hosts)
        host = choose(hosts, free, a.need, a.host)
        if host:
            break
        if time.time() > deadline:
            sys.exit(f"lan-run: no room after {a.wait_min:g} minutes\n{show(free)}")
        say(f"waiting for {a.need:g} GB of free memory\n{show(free)}")
        time.sleep(20)

    info = hosts[host]
    folder = f"{JOBS}/{time.strftime('%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    say(f"{host}: {folder}")
    if ssh(host, remote(info, "make", folder)).returncode:
        sys.exit(f"lan-run: could not make {folder} on {host}")

    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "job.sh"
        script.write_text(f'cd "$(dirname "$0")" || exit 1\n{a.command}\n', encoding="utf-8", newline="\n")
        for path in (str(script), *a.inputs):
            if subprocess.run(["scp", *SSH, "-q", "-r", path, f"{host}:{folder}/"]).returncode:
                sys.exit(f"lan-run: could not copy {path}")

    start = time.time()
    code = ssh(host, remote(info, "run", folder), capture=False, timeout=None).returncode
    say(f"exit code {code} after {time.time() - start:.0f} s")

    names = a.get
    if not names:
        sent = {"job.sh", *(os.path.basename(os.path.normpath(p)) for p in a.inputs)}
        names = [
            n for n in ssh(host, remote(info, "list", folder)).stdout.splitlines() if n and n not in sent
        ]
    os.makedirs(a.dest, exist_ok=True)
    missing = False
    for name in names:
        ok = subprocess.run(["scp", *SSH, "-q", "-r", f"{host}:{folder}/{name}", a.dest]).returncode == 0
        missing |= not ok
        say(f"{'got' if ok else 'COULD NOT GET'} {name}")

    if a.keep or code or missing:
        say(f"kept {host}:{folder}")
    else:
        ssh(host, remote(info, "remove", folder), timeout=120)
    sys.exit(code or int(missing))


def load_hosts(path):
    if not path.is_file():
        sys.exit(f"lan-run: {path} is missing. Copy hosts.example.json and edit it.")
    hosts = json.loads(path.read_text("utf-8"))
    for name, info in hosts.items():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._@-]*", name):
            sys.exit(f"lan-run: {name!r} is not an ssh host name")
        if info.get("os") not in PROBE or not {"reserve_gb", "max_need_gb"} <= info.keys():
            sys.exit(f"lan-run: {name} needs os ({', '.join(PROBE)}), reserve_gb and max_need_gb")
    if not hosts:
        sys.exit("lan-run: the hosts file is empty")
    return hosts


def main():
    ap = argparse.ArgumentParser(description="Run a job on the computer with the most free memory.")
    ap.add_argument("--hosts", type=Path, default=Path(__file__).with_name("hosts.json"))
    commands = ap.add_subparsers(dest="action", required=True)
    commands.add_parser("status", help="show the free memory of every computer")
    r = commands.add_parser("run", help="run one job")
    r.add_argument("--need", type=float, default=2, help="memory the job needs, in GB (default 2)")
    r.add_argument("--host", help="use this computer only")
    r.add_argument("--in", dest="inputs", action="append", default=[], help="file or folder to copy there")
    r.add_argument("--get", action="append", default=[], help="result to copy back")
    r.add_argument("--dest", default=".", help="where the results go (default: here)")
    r.add_argument("--keep", action="store_true", help="keep the job folder")
    r.add_argument("--wait-min", type=float, default=60, help="most minutes to wait for room (default 60)")
    r.add_argument("command", nargs="+", help="the command, after --")
    a = ap.parse_args()
    hosts = load_hosts(a.hosts)
    if a.action == "status":
        print(show(probe_all(hosts)))
        return
    a.command = a.command[0] if len(a.command) == 1 else shlex.join(a.command)
    run(hosts, a)


if __name__ == "__main__":
    main()
