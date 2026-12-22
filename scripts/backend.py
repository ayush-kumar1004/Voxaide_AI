"""Local Linux Docker only. No cloud CLI, remote context or image push."""
import argparse
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1] / "voxaide-backend"
LOCKDOWN = ["--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m,mode=1777",
            "--tmpfs", "/srv/static/audio:rw,nosuid,nodev,size=128m,uid=10001,gid=10001,mode=0700"]
LAB = ["--network=none", "-e", "APP_ENV=testing", "-e", "VOXAIDE_LAB=synthetic"]


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, **kwargs)


def output(*args):
    return docker(*args, stdout=subprocess.PIPE, text=True).stdout.strip()


def local_engine():
    if not shutil.which("docker"):
        raise SystemExit("Docker CLI missing. Install a local Linux container engine first.")
    if os.environ.get("DOCKER_HOST") or os.environ.get("BUILDX_BUILDER"):
        raise SystemExit("Unset remote Docker or builder overrides")
    endpoint = output("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not endpoint.startswith(("unix:///", "npipe://")) or output("info", "--format", "{{.OSType}}") != "linux":
        raise SystemExit("Requires a local Linux Docker engine")


def idle(volume):
    docker("volume", "inspect", volume, stdout=subprocess.DEVNULL)
    if output("ps", "-q", "--filter", "volume=" + volume):
        raise SystemExit("Stop the volume writer before maintenance")


def create(volume):
    if volume in output("volume", "ls", "-q").splitlines():
        raise SystemExit("Volume already exists. Choose a new destination.")
    docker("volume", "create", volume)


def mount(volume, readonly=False):
    return ["--mount", f"type=volume,src={volume},dst=/var/data" + (",readonly" if readonly else "")]


def helper(image, volume, mode, **streams):
    idle(volume)
    docker("run", "--pull=never", "--rm", "-i", *LOCKDOWN, *LAB,
           *mount(volume, mode == "backup"), image, "python", "ops/chroma.py", mode, **streams)


def digest(stream):
    stream.seek(0)
    value = hashlib.file_digest(stream, "sha256").hexdigest()
    stream.seek(0)
    return value


def archive(image, volume, file):
    # Publish a complete file atomically, never replacing an existing backup.
    with tempfile.TemporaryDirectory(dir=file.parent) as tmp:
        working = Path(tmp) / "snapshot"
        with working.open("x+b") as stream:
            helper(image, volume, "backup", stdout=stream)
            if stream.tell() == 0:
                raise RuntimeError("Empty backup")
            checksum = digest(stream)
        os.link(working, file)
    print("SHA256", checksum)
    return checksum


def recover(image, volume, file, checksum):
    with file.open("rb") as stream:
        if not hmac.compare_digest(digest(stream), checksum):
            raise SystemExit("Snapshot checksum mismatch")
        create(volume)
        helper(image, volume, "restore", stdin=stream)


def start(image, volume, name, runtime=None):
    idle(volume)
    options = LAB if runtime is None else [
        "--publish", "127.0.0.1:8000:8000", "--env-file", str(runtime),
        "-e", "APP_ENV=production", "-e", "DEPLOYMENT_STAGE=staging",
        "-e", "CHROMA_DIRECTORY=/var/data/index/chroma"]
    docker("run", "--pull=never", "--detach", "--name", name, "--stop-timeout=130",
           "--log-opt", "max-size=10m", "--log-opt", "max-file=3",
           *LOCKDOWN, *mount(volume), *options, image)
    try:
        path = "health" if runtime is None else "ready"
        for _ in range(30):
            if output("inspect", "-f", "{{.State.Running}}", name) != "true":
                break
            try:
                docker("exec", name, "python", "-c",
                       f"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/{path}',timeout=4).close()",
                       stderr=subprocess.DEVNULL)
                print("PASS /" + path)
                return
            except subprocess.CalledProcessError:
                time.sleep(2)
        raise RuntimeError("Startup failed. Inspect docker logs " + name)
    except BaseException:
        docker("stop", name)
        raise


HTTP_CHECK = """
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from urllib.request import urlopen
from urllib.error import HTTPError

def probe(pair):
    path, expected = pair
    before = perf_counter()
    try:
        response = urlopen('http://127.0.0.1:8000' + path, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        response.read()
        if response.status != expected:
            raise RuntimeError(f'{path} returned {response.status}, expected {expected}')
    return (perf_counter() - before) * 1000

cases = [('/health', 200), ('/ready', 503), ('/api/companies/alpha/appointments', 401)]
with ThreadPoolExecutor(max_workers=8) as pool:
    times = sorted(pool.map(probe, cases * 24))
print(f'PASS {len(times)} loopback requests, concurrency 8, p95 {times[68]:.1f} ms')
"""


def smoke(image):
    name = "voxaide-lab-" + secrets.token_hex(8)
    restored = name + "-restored"
    create(name)
    try:
        helper(image, name, "seed")
        before = time.monotonic()
        try:
            start(image, name, name)
            print(f"Time to first healthy probe: {time.monotonic() - before:.2f} s")
            docker("exec", name, "python", "-c", HTTP_CHECK)
            docker("stats", "--no-stream", "--format", "Post-test CPU {{.CPUPerc}} RAM {{.MemUsage}}", name)
        finally:
            if name in output("ps", "-a", "--format", "{{.Names}}").splitlines():
                docker("stop", name)
                docker("rm", name)
        helper(image, name, "verify")
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "lab.tar.gz"
            checksum = archive(image, name, file)
            recover(image, restored, file, checksum)
            try:
                helper(image, restored, "verify")
            finally:
                docker("volume", "rm", restored)
    finally:
        docker("volume", "rm", name)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "smoke", "init", "deploy", "backup", "restore"])
    parser.add_argument("--tag", default="local")
    parser.add_argument("--volume")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--allow-staging-network", action="store_true",
                        help="Permit staging Firebase reads and external API traffic")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9][a-z0-9-]{0,47}", args.tag):
        parser.error("Use a lowercase release tag")
    image = "voxaide-backend:" + args.tag
    volume = args.volume
    action = args.action
    if action not in ("build", "smoke") and not re.fullmatch("voxaide-index-[a-z0-9-]+", volume or ""):
        parser.error("Specify --volume voxaide-index-<name>")
    if action in ("backup", "restore") and not args.file:
        parser.error("Specify --file")
    if action == "restore" and not re.fullmatch("[a-f0-9]{64}", args.sha256 or ""):
        parser.error("Specify --sha256 from the trusted backup record")
    if action == "deploy" and (not args.env_file or not args.env_file.is_file()
                               or args.env_file.resolve().is_relative_to(ROOT.parent)):
        parser.error("Deploy needs a private staging --env-file outside the repository")
    if action == "deploy" and not args.allow_staging_network:
        parser.error("Use smoke offline. Real deployment requires --allow-staging-network")
    local_engine()
    if action == "build":
        docker("build", "-t", image, str(ROOT))
    elif action == "smoke":
        smoke(image)
    elif action == "init":
        create(volume)
    elif action == "deploy":
        start(image, volume, "voxaide-api-" + args.tag, args.env_file)
    elif action == "backup":
        archive(image, volume, args.file)
    else:
        recover(image, volume, args.file, args.sha256)


if __name__ == "__main__":
    main()
