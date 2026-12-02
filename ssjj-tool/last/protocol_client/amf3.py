"""AMF3 subset used by the lobby RPC envelope.

The wire layout is verified against the bundled AIR preloader's TcpSocket and
LoginProtocol. Each packet has fresh AMF string/object/trait reference tables.
"""

from __future__ import annotations

import struct
from typing import Any


class AmfError(ValueError):
    pass


class Encoder:
    def __init__(self) -> None:
        self.out = bytearray()
        self.strings: dict[str, int] = {}

    def u29(self, number: int) -> None:
        number &= 0x1FFFFFFF
        if number < 0x80:
            self.out.append(number)
        elif number < 0x4000:
            self.out.extend(((number >> 7) | 0x80, number & 0x7F))
        elif number < 0x200000:
            self.out.extend(((number >> 14) | 0x80, ((number >> 7) & 0x7F) | 0x80,
                             number & 0x7F))
        else:
            self.out.extend(((number >> 22) | 0x80, ((number >> 15) & 0x7F) | 0x80,
                             ((number >> 8) & 0x7F) | 0x80, number & 0xFF))

    def string_body(self, value: str) -> None:
        if value == "":
            self.u29(1)
        elif value in self.strings:
            self.u29(self.strings[value] << 1)
        else:
            raw = value.encode("utf-8")
            self.strings[value] = len(self.strings)
            self.u29((len(raw) << 1) | 1)
            self.out.extend(raw)

    def value(self, value: Any) -> None:
        if value is None:
            self.out.append(1)
        elif value is False:
            self.out.append(2)
        elif value is True:
            self.out.append(3)
        elif isinstance(value, int) and -(1 << 28) <= value < (1 << 28):
            self.out.append(4)
            self.u29(value)
        elif isinstance(value, (float, int)):
            self.out.append(5)
            self.out.extend(struct.pack(">d", float(value)))
        elif isinstance(value, str):
            self.out.append(6)
            self.string_body(value)
        elif isinstance(value, (list, tuple)):
            self.out.append(9)
            self.u29((len(value) << 1) | 1)
            self.string_body("")
            for item in value:
                self.value(item)
        elif isinstance(value, dict):
            cls_name = value.get("$class")
            if isinstance(cls_name, str) and cls_name:
                keys = [str(k) for k in value.keys() if k != "$class"]
                self.out.append(10)
                self.u29((len(keys) << 4) | 0x03)  # sealed typed object, inline trait/object
                self.string_body(cls_name)
                for k in keys:
                    self.string_body(k)
                for k in keys:
                    self.value(value[k])
            else:
                self.out.append(10)
                self.u29(0x0B)  # anonymous, dynamic, no sealed members
                self.string_body("")
                for key, item in value.items():
                    self.string_body(str(key))
                    self.value(item)
                self.string_body("")
        else:
            raise AmfError(f"unsupported AMF value: {type(value).__name__}")

    def apc(self, function: str, parameters: list[Any]) -> bytes:
        self.out.append(10)
        self.u29(0x2B)  # two sealed members + dynamic + inline trait/object
        self.string_body("common.net.APC")
        self.string_body("functionName")
        self.string_body("parameters")
        self.value(function)
        self.value(parameters)
        self.string_body("")
        return bytes(self.out)


class Decoder:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.strings: list[str] = []
        self.objects: list[Any] = []
        self.traits: list[tuple[str, bool, bool, list[str]]] = []

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > len(self.data):
            raise AmfError("truncated AMF packet")
        value = self.data[self.pos:self.pos + count]
        self.pos += count
        return value

    def byte(self) -> int:
        return self.take(1)[0]

    def u29(self) -> int:
        value = 0
        for _ in range(3):
            part = self.byte()
            if part < 128:
                return (value << 7) | part
            value = (value << 7) | (part & 127)
        return (value << 8) | self.byte()

    def string_body(self) -> str:
        header = self.u29()
        if not (header & 1):
            try:
                return self.strings[header >> 1]
            except IndexError as exc:
                raise AmfError("invalid string reference") from exc
        size = header >> 1
        if size == 0:
            return ""
        value = self.take(size).decode("utf-8", "replace")
        self.strings.append(value)
        return value

    def value(self) -> Any:
        marker = self.byte()
        if marker in (0, 1):
            return None
        if marker == 2:
            return False
        if marker == 3:
            return True
        if marker == 4:
            value = self.u29()
            return value - (1 << 29) if value & (1 << 28) else value
        if marker == 5:
            return struct.unpack(">d", self.take(8))[0]
        if marker == 6:
            return self.string_body()
        if marker in (7, 11):
            header = self.u29()
            if not header & 1:
                return self.objects[header >> 1]
            value = self.take(header >> 1).decode("utf-8", "replace")
            self.objects.append(value)
            return value
        if marker == 8:
            header = self.u29()
            if not header & 1:
                return self.objects[header >> 1]
            value = {"$date": struct.unpack(">d", self.take(8))[0]}
            self.objects.append(value)
            return value
        if marker == 9:
            header = self.u29()
            if not header & 1:
                return self.objects[header >> 1]
            size = header >> 1
            result: list[Any] = []
            self.objects.append(result)
            assoc = {}
            while key := self.string_body():
                assoc[key] = self.value()
            result.extend(self.value() for _ in range(size))
            if assoc:
                assoc["$dense"] = result
                self.objects[-1] = assoc
                return assoc
            return result
        if marker == 10:
            header = self.u29()
            if not header & 1:
                return self.objects[header >> 1]
            if header & 3 == 1:
                trait = self.traits[header >> 2]
            else:
                external = bool(header & 4)
                dynamic = bool(header & 8)
                name = self.string_body()
                names = [self.string_body() for _ in range(header >> 4)]
                trait = (name, dynamic, external, names)
                self.traits.append(trait)
            name, dynamic, external, names = trait
            result = {"$class": name} if name else {}
            self.objects.append(result)
            if external:
                result["$value"] = self.value()
                return result
            for key in names:
                result[key] = self.value()
            if dynamic:
                while key := self.string_body():
                    result[key] = self.value()
            return result
        if marker == 12:
            header = self.u29()
            if not header & 1:
                return self.objects[header >> 1]
            value = self.take(header >> 1)
            self.objects.append(value)
            return value
        raise AmfError(f"unsupported AMF marker 0x{marker:02x}")


def encode_apc(function: str, parameters: list[Any]) -> bytes:
    return Encoder().apc(function, parameters)


def decode_apc(data: bytes) -> dict[str, Any]:
    result = Decoder(data).value()
    if not isinstance(result, dict) or not isinstance(result.get("functionName"), str):
        raise AmfError("invalid lobby APC")
    return result
