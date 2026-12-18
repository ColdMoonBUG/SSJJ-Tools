r"""统一业务返回模型：消除静默返回 None / 吞异常的问题。

所有 features/* 与 services/* 的公开方法均可返回 ``ServiceResult``，
调用方（UI / CLI / 测试）始终能拿到明确的 ``ok / data / message / error / code``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ServiceResult:
    ok: bool
    data: Any = None
    message: str = ""
    error: str = ""
    code: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.ok

    @property
    def summary(self) -> str:
        return self.message if self.ok else (self.error or self.message or "操作失败")

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": self.ok,
            "data": self.data,
            "message": self.message,
            "error": self.error,
            "code": self.code,
        }
        if self.meta:
            out["meta"] = dict(self.meta)
        return out

    @classmethod
    def success(cls, data: Any = None, message: str = "", code: str = "OK",
                **meta: Any) -> "ServiceResult":
        return cls(ok=True, data=data, message=message, error="", code=code, meta=meta)

    @classmethod
    def failure(cls, error: str, code: str = "ERROR", data: Any = None,
                message: str = "", **meta: Any) -> "ServiceResult":
        return cls(ok=False, data=data, message=message or error, error=error, code=code, meta=meta)
