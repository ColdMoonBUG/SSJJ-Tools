import threading
from types import SimpleNamespace

from protocol_client.observer_follower import ObserverFollower
from protocol_client.ui_server import ClientState


def test_follower_detects_main_room_and_battle_state():
    follower = ObserverFollower()
    entered = []
    left = []

    def enter(room_id, password):
        entered.append((room_id, password))
        follower.joined_room = True
        follower.current_room = {"roomId": room_id}
        return {"functionName": "callBackJoinRoom", "parameters": [1]}

    follower._enter_room_as_observer = enter
    follower._leave_battle_and_room = lambda: left.append(True)
    follower.session = SimpleNamespace(main=True, channel=True, joined_room=False)
    follower.target_room = None
    follower.bridge = None
    follower._enter_battle_headless = lambda room: entered.append(("battle", room))

    main = SimpleNamespace(
        joined_room=True,
        current_room={"roomId": 12345},
        current_channel_id=82,
        _room_password="222",
        battle_bridge=SimpleNamespace(up_tcp=object()),
        _last_battle_pid=0,
    )
    follower.sync_from_main(main)
    assert entered == [(12345, "222"), ("battle", 12345)]

    main.battle_bridge = None
    follower.sync_from_main(main)
    assert left == []

    main.joined_room = False
    main.current_room = None
    follower.sync_from_main(main)
    assert left == [True]


def test_client_state_syncs_follower_on_background_loop(monkeypatch):
    monkeypatch.setattr(ClientState, "__init__", lambda self, replay_capture=False: None)
    state = ClientState()
    state.lock = threading.RLock()
    state._login_lock = threading.RLock()
    state._stop_event = threading.Event()
    state.follower = ObserverFollower()
    state.logout = lambda: None
    calls = []
    state.follower.sync_from_main = lambda session: calls.append(session)
    state._trigger_battle_launch = lambda sess, ticket: None
    sess = SimpleNamespace(
        main=True,
        channel=True,
        send_heartbeat=lambda: None,
        poll_channel_events=lambda timeout: [],
        lock=state.lock,
        pending_battle_ticket=None,
    )
    state.session = sess
    state._background_loop(_once=True)
    assert calls == [sess]
