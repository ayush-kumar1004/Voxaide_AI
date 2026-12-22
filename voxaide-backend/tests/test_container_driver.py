"""Offline checks of container arguments and maintenance guards. No Docker calls."""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "driver", Path(__file__).resolve().parents[2] / "scripts/backend.py")
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


def test_snapshot_integrity_before_create(tmp_path, monkeypatch):
    calls = []
    def transport(image, volume, mode, **pipes):
        if mode == "backup":
            pipes["stdout"].write(b"lab bytes")
        else:
            calls.append(pipes["stdin"].read())

    monkeypatch.setattr(driver, "helper", transport)
    monkeypatch.setattr(driver, "create", calls.append)
    path = tmp_path / "archive.tar.gz"
    checksum = driver.archive("img", "source", path)
    with pytest.raises(FileExistsError):
        driver.archive("img", "source", path)
    driver.recover("img", "fresh", path, checksum)
    assert calls == ["fresh", b"lab bytes"]
    path.write_bytes(b"changed")
    with pytest.raises(SystemExit, match="checksum"):
        driver.recover("img", "never-created", path, checksum)
    assert len(calls) == 2


def test_active_writer_blocked(monkeypatch):
    calls = []
    monkeypatch.setattr(driver, "docker", lambda *args, **kwargs: calls.append(args))
    monkeypatch.setattr(driver, "output", lambda *args: "running-container")
    with pytest.raises(SystemExit, match="Stop"):
        driver.helper("img", "busy", "backup")
    assert calls == [("volume", "inspect", "busy")]


def test_smoke_never_publishes_or_loads_credentials(monkeypatch):
    calls = []
    monkeypatch.setattr(driver, "docker", lambda *args, **kwargs: calls.append(args))
    monkeypatch.setattr(driver, "output", lambda *args: "true" if args[0] == "inspect" else "")
    driver.start("img", "synthetic", "lab")
    run = calls[1]
    assert "--network=none" in run and "APP_ENV=testing" in run
    assert "--publish" not in run and "--env-file" not in run
    assert "--read-only" in run and "--cap-drop=ALL" in run


def test_remote_engine_rejected(monkeypatch):
    monkeypatch.setattr(driver.shutil, "which", lambda _: "docker")
    monkeypatch.setenv("DOCKER_HOST", "ssh://example.invalid")
    with pytest.raises(SystemExit, match="remote"):
        driver.local_engine()


def test_deploy_requires_network_opt_in(monkeypatch, tmp_path):
    import sys
    private = tmp_path / "staging.env"
    private.touch()
    monkeypatch.setattr(sys, "argv", ["backend.py", "deploy", "--volume",
                                     "voxaide-index-lab", "--env-file", str(private)])
    monkeypatch.setattr(driver, "local_engine", lambda: pytest.fail("unexpected Docker"))
    with pytest.raises(SystemExit) as exc:
        driver.main()
    assert exc.value.code == 2
