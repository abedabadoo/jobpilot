"""A healthy port is not proof that the installed application owns it."""

import pytest

from jobpilot.service_identity import compatibility_issues, owns_service, retire_service


def identity(tmp_path):
    return {
        "ok": True,
        "version": "1.5.8",
        "build_sha": "a" * 40,
        "protocol_version": 2,
        "capabilities": ["resumeforge.manual.open", "resumeforge.job.open", "service.drain"],
        "data_dir": str(tmp_path / "data"),
        "source_root": str(tmp_path / "app"),
        "pid": 100,
    }


def test_matching_identity_reuses_service(tmp_path):
    expected = identity(tmp_path)
    assert not compatibility_issues(dict(expected), expected)


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", "1.5.7"),
        ("build_sha", "b" * 40),
        ("data_dir", "/different-profile"),
        ("source_root", "/different-install"),
        ("protocol_version", 1),
        ("capabilities", []),
    ],
)
def test_incompatible_service_is_not_reused(tmp_path, field, value):
    expected = identity(tmp_path)
    actual = {**expected, field: value}
    assert compatibility_issues(actual, expected)


def test_old_backend_ownership_needs_correct_pid_command_and_data(tmp_path):
    paths = {
        "source": str(tmp_path / "app"),
        "desktop_exe": str(tmp_path / "app/JobPilot.exe"),
        "python": str(tmp_path / "data/runtime/python.exe"),
    }
    health = {"ok": True, "version": "1.5.7", "pid": 100, "data_dir": str(tmp_path / "data")}
    details = {
        "pid": 100,
        "parent_pid": 90,
        "command": str(paths["python"]) + " -m jobpilot.service --port 8765",
    }
    assert owns_service(health, paths, tmp_path / "data", details, recorded_pid=90)
    assert not owns_service(
        health,
        paths,
        tmp_path / "data",
        {**details, "command": "unrelated application"},
        recorded_pid=90,
    )
    assert not owns_service(health, paths, tmp_path / "data", details, recorded_pid=500)
    assert not owns_service(
        {**health, "data_dir": str(tmp_path / "other")},
        paths,
        tmp_path / "data",
        details,
        recorded_pid=90,
    )


def test_busy_owned_service_drains_without_forcing_or_changing_preferences():
    calls = []
    states = iter([{"ok": True}, None])
    times = iter([0, 0, 1, 2])

    def shutdown():
        calls.append("shutdown")
        if calls.count("shutdown") == 1:
            raise OSError("operation active")

    retire_service(
        shutdown=shutdown,
        refresh=lambda: next(states),
        drain=lambda: calls.append("drain"),
        sleep=lambda n: None,
        clock=lambda: next(times),
        seconds=10,
    )
    assert calls == ["drain", "shutdown", "shutdown"]


def test_busy_service_timeout_is_actionable_and_never_kills_a_process():
    times = iter([0, 0, 2])
    with pytest.raises(RuntimeError, match="finish"):
        retire_service(
            shutdown=lambda: (_ for _ in ()).throw(OSError("busy")),
            refresh=lambda: {"ok": True},
            sleep=lambda n: None,
            clock=lambda: next(times),
            seconds=1,
        )


def test_abandoned_drain_restores_operation_scheduling():
    calls = []
    times = iter([0, 0, 2])
    with pytest.raises(RuntimeError):
        retire_service(
            shutdown=lambda: (_ for _ in ()).throw(OSError("busy")),
            refresh=lambda: {"ok": True},
            drain=lambda: calls.append("drain"),
            cancel_drain=lambda: calls.append("resume"),
            sleep=lambda n: None,
            clock=lambda: next(times),
            seconds=1,
        )
    assert calls == ["drain", "resume"]
