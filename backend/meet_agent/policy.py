"""Declarative Meeting Safety Policy Engine for MeetAgent v0.2.0.

Enforces outbound speech/chat rate limits, secret/sensitive-pattern interception,
high-risk tool HITL approval forcing, quiet-hours / mute safeguards, and keeps a
bounded audit log of policy decisions for post-meeting recap exports.
"""

from __future__ import annotations

import json
import re
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

DEFAULT_SECRET_PATTERNS: tuple[str, ...] = (
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----",
    r"\bsk-(?:proj-|ant-|live-|test-|demo-)?[A-Za-z0-9_-]{16,}\b",
    r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b",
    r"\bgithub_pat_[A-Za-z0-9_]{22,}\b",
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b",
    r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}\b",
)

DEFAULT_FORCE_HITL_TOOLS: tuple[str, ...] = (
    "delete",
    "remove",
    "unlink",
    "rm",
    "shell",
    "exec",
    "powershell",
    "bash",
    "git_push",
    "payment",
    "transfer",
    "email_send",
)


class QuietHours(BaseModel):
    start: str = "23:00"  # HH:MM local/UTC wall clock
    end: str = "07:00"


class MeetingPolicy(BaseModel):
    enabled: bool = True
    muted: bool = False
    max_speaks_per_minute: int = Field(default=6, ge=0, le=120)
    max_chats_per_minute: int = Field(default=20, ge=0, le=240)
    blocked_patterns: list[str] = Field(default_factory=list)
    block_secrets: bool = True
    force_hitl_tools: list[str] = Field(default_factory=lambda: list(DEFAULT_FORCE_HITL_TOOLS))
    quiet_hours: QuietHours | None = None
    allow_chat_during_quiet_hours: bool = True


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    action: Literal["allow", "deny", "rate_limit", "quiet_hours", "require_hitl"]
    rule: str
    reason: str


def _parse_hhmm(value: str) -> int | None:
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(value or ""))
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


def is_within_quiet_hours(qh: QuietHours | None, now_dt: datetime | None = None) -> bool:
    if qh is None:
        return False
    start = _parse_hhmm(qh.start)
    end = _parse_hhmm(qh.end)
    if start is None or end is None or start == end:
        return False
    dt = now_dt if now_dt is not None else datetime.now(timezone.utc)
    cur = dt.hour * 60 + dt.minute
    if start < end:
        return start <= cur < end
    # Overnight window (e.g. 23:00 -> 07:00)
    return cur >= start or cur < end


def load_policy_file(path: Path) -> MeetingPolicy:
    """Load a declarative MeetingPolicy from a JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Policy file must contain a JSON object.")
    return MeetingPolicy.model_validate(raw)


class MeetingPolicyEngine:
    """Stateful evaluator for outbound meeting communications and tool approvals."""

    def __init__(self, policy: MeetingPolicy | None = None, *, max_events: int = 200) -> None:
        self.policy: MeetingPolicy = policy or MeetingPolicy()
        self._speak_times: deque[float] = deque()
        self._chat_times: deque[float] = deque()
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._secret_regexes = [re.compile(p, re.IGNORECASE) for p in DEFAULT_SECRET_PATTERNS]
        self._custom_regexes: list[re.Pattern[str]] = []
        self._compile_custom()

    def _compile_custom(self) -> None:
        compiled: list[re.Pattern[str]] = []
        for pattern in self.policy.blocked_patterns:
            text = str(pattern or "").strip()
            if not text:
                continue
            try:
                compiled.append(re.compile(text, re.IGNORECASE))
            except re.error:
                compiled.append(re.compile(re.escape(text), re.IGNORECASE))
        self._custom_regexes = compiled

    def update_policy(self, policy: MeetingPolicy) -> None:
        self.policy = policy
        self._compile_custom()
        self._record("policy_updated", "allow", "update", "Meeting policy updated.")

    def _record(self, channel: str, action: str, rule: str, reason: str, preview: str = "") -> None:
        self._events.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "channel": channel,
                "action": action,
                "rule": rule,
                "reason": reason,
                "preview": preview[:80],
            }
        )

    def get_events(self) -> list[dict[str, Any]]:
        return list(self._events)

    def _check_text_safety(self, text: str) -> PolicyDecision | None:
        if self.policy.block_secrets:
            for rx in self._secret_regexes:
                if rx.search(text):
                    return PolicyDecision(
                        allowed=False,
                        action="deny",
                        rule="secret_leak_guard",
                        reason="Outbound message blocked: potential credential or private key detected.",
                    )
        for rx in self._custom_regexes:
            if rx.search(text):
                return PolicyDecision(
                    allowed=False,
                    action="deny",
                    rule="blocked_pattern",
                    reason=f"Outbound message matched blocked policy pattern ({rx.pattern}).",
                )
        return None

    def _check_rate(self, window: deque[float], limit: int, channel: str, now_mono: float) -> PolicyDecision | None:
        cutoff = now_mono - 60.0
        while window and window[0] < cutoff:
            window.popleft()
        if limit == 0 or len(window) >= limit:
            return PolicyDecision(
                allowed=False,
                action="rate_limit",
                rule=f"{channel}_rate_limit",
                reason=f"Outbound {channel} rate limit reached ({limit}/min).",
            )
        return None

    def evaluate_chat(
        self,
        text: str,
        *,
        now_mono: float | None = None,
        now_dt: datetime | None = None,
    ) -> PolicyDecision:
        if not self.policy.enabled:
            return PolicyDecision(True, "allow", "disabled", "Policy disabled.")
        if self.policy.muted:
            d = PolicyDecision(False, "deny", "global_mute", "Outbound chat blocked: meeting policy mute is active.")
            self._record("chat", d.action, d.rule, d.reason, text)
            return d
        if not self.policy.allow_chat_during_quiet_hours and is_within_quiet_hours(self.policy.quiet_hours, now_dt):
            d = PolicyDecision(False, "quiet_hours", "quiet_hours", "Outbound chat silenced during quiet hours.")
            self._record("chat", d.action, d.rule, d.reason, text)
            return d
        safety = self._check_text_safety(text)
        if safety:
            self._record("chat", safety.action, safety.rule, safety.reason, "[redacted]")
            return safety
        ts = time.monotonic() if now_mono is None else now_mono
        rate = self._check_rate(self._chat_times, self.policy.max_chats_per_minute, "chat", ts)
        if rate:
            self._record("chat", rate.action, rate.rule, rate.reason, text)
            return rate
        self._chat_times.append(ts)
        return PolicyDecision(True, "allow", "ok", "Allowed.")

    def evaluate_speak(
        self,
        text: str,
        *,
        now_mono: float | None = None,
        now_dt: datetime | None = None,
    ) -> PolicyDecision:
        if not self.policy.enabled:
            return PolicyDecision(True, "allow", "disabled", "Policy disabled.")
        if self.policy.muted:
            d = PolicyDecision(False, "deny", "global_mute", "Outbound TTS silenced: meeting policy mute is active.")
            self._record("speak", d.action, d.rule, d.reason, text)
            return d
        if is_within_quiet_hours(self.policy.quiet_hours, now_dt):
            d = PolicyDecision(False, "quiet_hours", "quiet_hours", "Outbound TTS silenced during quiet hours.")
            self._record("speak", d.action, d.rule, d.reason, text)
            return d
        safety = self._check_text_safety(text)
        if safety:
            self._record("speak", safety.action, safety.rule, safety.reason, "[redacted]")
            return safety
        ts = time.monotonic() if now_mono is None else now_mono
        rate = self._check_rate(self._speak_times, self.policy.max_speaks_per_minute, "speak", ts)
        if rate:
            self._record("speak", rate.action, rate.rule, rate.reason, text)
            return rate
        self._speak_times.append(ts)
        return PolicyDecision(True, "allow", "ok", "Allowed.")

    def evaluate_tool(self, tool_name: str) -> PolicyDecision:
        if not self.policy.enabled:
            return PolicyDecision(True, "allow", "disabled", "Policy disabled.")
        lower = str(tool_name or "").lower()
        for token in self.policy.force_hitl_tools:
            t = token.strip().lower()
            if t and t in lower:
                d = PolicyDecision(
                    allowed=False,
                    action="require_hitl",
                    rule=f"force_hitl:{t}",
                    reason=f"Tool '{tool_name}' requires explicit human approval under meeting policy.",
                )
                self._record("tool", d.action, d.rule, d.reason, tool_name)
                return d
        return PolicyDecision(True, "allow", "ok", "Allowed.")
