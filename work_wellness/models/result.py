"""The single result shape every tool returns.

ok=True  -> data holds the answer
ok=False -> error holds a stable code, a human message and a hint for fixing it

A uniform shape lets the model read every tool the same way, and lets it
recover from errors (the hint tells it what to try or what to tell the user).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ..utils import errors


class ErrorInfo(BaseModel):
    code: str
    message: str
    hint: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    ok: bool
    data: dict[str, Any] | None = None
    error: ErrorInfo | None = None
    warnings: list[str] = Field(default_factory=list)

    @classmethod
    def success(cls, data: dict[str, Any], warnings: list[str] | None = None) -> "ToolResult":
        return cls(ok=True, data=data, warnings=warnings or [])

    @classmethod
    def failure(cls, code: str, message: str, details: dict[str, Any] | None = None,
                hint: str | None = None) -> "ToolResult":
        return cls(
            ok=False,
            error=ErrorInfo(code=code, message=message, hint=hint or errors.HINTS.get(code, ""),
                            details=details or {}),
        )
