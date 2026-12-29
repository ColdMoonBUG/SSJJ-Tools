import asyncio
import json

import pytest

from protocol_client.chat_relay_sim import LocalChatRelay


def test_room_broadcast_and_leave():
    async def scenario():
        relay = LocalChatRelay()
        _, first = relay.join("room-7")
        _, second = relay.join("room-7")
        _, other_room = relay.join("room-8")

        message = await relay.send("room-7", "game-123", "你好")
        assert message == {"roomId": "room-7", "gameId": "game-123", "text": "你好"}
        assert json.loads(first.get_nowait()) == message
        assert json.loads(second.get_nowait()) == message
        assert other_room.empty()

        relay.leave("room-7", second)
        message = await relay.send("room-7", "game-456", "again")
        assert json.loads(first.get_nowait()) == message
        assert second.empty()

        relay.leave("room-7", first)
        assert "room-7" not in relay.rooms

    asyncio.run(scenario())


def test_message_validation():
    async def scenario():
        relay = LocalChatRelay()
        with pytest.raises(ValueError):
            await relay.send("r", "g", " ")
        with pytest.raises(ValueError):
            await relay.send("r", "g", "x" * 501)

    asyncio.run(scenario())


def test_slow_subscriber_does_not_block_broadcast():
    async def scenario():
        relay = LocalChatRelay()
        _, slow = relay.join("room-7")
        _, fast = relay.join("room-7")

        for index in range(slow.maxsize + 1):
            message = await relay.send("room-7", "game-123", str(index))
            assert json.loads(fast.get_nowait()) == message

        assert slow.full()
        assert json.loads(slow.get_nowait())["text"] == "1"

    asyncio.run(asyncio.wait_for(scenario(), timeout=2))
