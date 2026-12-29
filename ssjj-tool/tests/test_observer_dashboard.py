import json
from pathlib import Path
from unittest.mock import patch

from protocol_client.observer_follower import ObserverFollower
from protocol_client.ui_server import ClientState

from toolbox import backend, quick_login


def test_observer_profile_roundtrip(monkeypatch):
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        monkeypatch.setattr(quick_login, "OBSERVER_CONFIG_PATH", Path(folder) / "observer.json")
        ok, _ = quick_login.save_observer_profile(
            "1000000001", "pass", "联通二区",
            chat_to_game=True, relay_port=8765, members={"a" * 32: "12345"},
        )
        assert ok
        prof = quick_login.load_observer_profile()
        assert prof["username"] == "1000000001"
        assert prof["password"] == "pass"
        assert prof["sid"] == 5
        assert prof["chatToGame"] is True
        assert prof["relayPort"] == 8765
        assert prof["members"] == {"a" * 32: "12345"}


def test_observer_env_boots_follower():
    env = {
        "SSJJ_OBSERVER_USERNAME": "observer1",
        "SSJJ_OBSERVER_PASSWORD": "secret",
        "SSJJ_OBSERVER_SID": "5",
        "SSJJ_OBSERVER_CHAT_TO_GAME": "1",
        "SSJJ_CHAT_RELAY_PORT": "8765",
    }
    with patch.dict("protocol_client.ui_server.os.environ", env, clear=False):
        state = ClientState.__new__(ClientState)
        state.sid = 5
        state.server_name = "联通二区"
        state.last_error = ""
        state.follower = ObserverFollower()
        state._configure_observer_from_env()
    assert state.follower.username == "observer1"
    assert state.follower.chat_to_game is True
    assert state.follower._status == "已配置，等待跟随大号"


def test_launch_local_client_passes_observer_env(monkeypatch):
    import tempfile

    tool_root = Path(backend.__file__).parent
    with tempfile.TemporaryDirectory() as folder:
        with patch.object(backend, "IS_FROZEN", False), patch.object(
            backend, "HERE", tool_root
        ), patch.object(backend, "DATA", Path(folder)), patch.object(
            backend, "risk_inject_start", return_value=(True, "")
        ), patch.object(backend.subprocess, "Popen") as popen:
            proc = popen.return_value
            proc.stdin = None
            proc.poll.return_value = None

            popen_calls = []

            def fake_popen(*args, **kwargs):
                if "env" not in kwargs:
                    return proc
                popen_calls.append(kwargs)
                Path(kwargs["env"]["SSJJ_CHAT_RELAY_STATUS"]).write_text(
                    json.dumps({"ok": True, "url": "http://127.0.0.1:1/"}), encoding="utf-8"
                )
                return proc

            popen.side_effect = fake_popen
            ok, _ = backend.launch_local_client(
                "main", "pwd", "联通二区",
                observer={"username": "obs", "password": "op", "sid": 5,
                          "chatToGame": False, "relayPort": 8765,
                          "members": {"a" * 32: "99"}},
            )
            assert ok
            env = popen_calls[0]["env"]
            assert env["SSJJ_OBSERVER_USERNAME"] == "obs"
            assert env["SSJJ_OBSERVER_PASSWORD"] == "op"
            assert env["SSJJ_CHAT_RELAY_PORT"] == "8765"
            assert json.loads(env["SSJJ_CHAT_RELAY_MEMBERS"]) == {"a" * 32: "99"}


def test_start_chat_relay_frpc_auto_starts(monkeypatch):
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        frpc_dir = Path(folder)
        (frpc_dir / "frpc.exe").write_bytes(b"")
        (frpc_dir / "frpc-webproxy.toml").write_text("serverAddr = 'x'\n", encoding="utf-8")
        with patch("psutil.process_iter", return_value=[]), patch.object(backend.subprocess, "Popen") as popen:
            ok, msg = backend.start_chat_relay_frpc(frpc_dir=frpc_dir, popen=popen)
            assert ok
            assert "25578" in msg
            assert "-c" in popen.call_args.args[0]
            assert popen.call_args.args[0][-1].endswith("frpc-webproxy.toml")

