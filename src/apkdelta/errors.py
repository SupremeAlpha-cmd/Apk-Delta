"""Structured errors for apkdelta CLI and MCP responses."""

from __future__ import annotations


class ApkDeltaError(Exception):
    """Actionable error with machine-readable code and optional recovery hint."""

    def __init__(self, code: str, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def to_dict(self) -> dict[str, str]:
        data: dict[str, str] = {"error": self.code, "message": self.message}
        if self.hint:
            data["hint"] = self.hint
        return data

    def format_text(self) -> str:
        if self.hint:
            return f"[{self.code}] {self.message} (hint: {self.hint})"
        return f"[{self.code}] {self.message}"
