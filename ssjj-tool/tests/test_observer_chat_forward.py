from types import SimpleNamespace

from protocol_client.observer_follower import ObserverFollower


def test_chat_forward_to_main_game():
    follower = ObserverFollower()
    follower.chat_to_game = True
    relayed = []
    main_bridge = SimpleNamespace(relay_chat_to_client=lambda raw: relayed.append(raw))
    follower.main_session = SimpleNamespace(battle_bridge=main_bridge)
    booth = SimpleNamespace(_handle_channel_push=lambda msg: None)
    follower._install_chat_forward(booth)
    booth._handle_channel_push({
        "functionName": "callBackAddBattleMessage",
        "parameters": ["<message from='Bob'><body>111</body></message>"],
    })
    assert len(relayed) == 1
    assert "111" in relayed[0]
