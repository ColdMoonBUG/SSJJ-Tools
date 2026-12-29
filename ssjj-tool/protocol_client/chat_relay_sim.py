"""Local-only WebSocket-style chat relay simulation; never connects to game servers."""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Room:
    room_id: str
    clients: set[asyncio.Queue[str]] = field(default_factory=set)

    async def publish(self, message: dict[str, Any]) -> None:
        payload = json.dumps(message, ensure_ascii=False)
        for queue in tuple(self.clients):
            if queue.full():
                queue.get_nowait()
                queue.task_done()
            queue.put_nowait(payload)


class LocalChatRelay:
    """In-memory room relay for UI and integration development."""

    def __init__(self) -> None:
        self.rooms: dict[str, Room] = {}

    def join(self, room_id: str) -> tuple[Room, asyncio.Queue[str]]:
        room = self.rooms.setdefault(str(room_id), Room(str(room_id)))
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
        room.clients.add(queue)
        return room, queue

    async def send(self, room_id: str, game_id: str, text: str) -> dict[str, str]:
        body = str(text).strip()
        if not body or len(body) > 500:
            raise ValueError("message must contain 1–500 characters")
        message = {"roomId": str(room_id), "gameId": str(game_id), "text": body}
        room = self.rooms.setdefault(str(room_id), Room(str(room_id)))
        await room.publish(message)
        return message

    def leave(self, room_id: str, queue: asyncio.Queue[str]) -> None:
        room = self.rooms.get(str(room_id))
        if room:
            room.clients.discard(queue)
            if not room.clients:
                self.rooms.pop(str(room_id), None)
