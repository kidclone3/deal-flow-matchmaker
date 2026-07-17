"""RPC transport for pi/feynman agent runtimes (spec §4, R3, R7).

Protocol (verified):
  →  {"id": N, "type": "prompt", "message": "<task text>"}
  ←  {"id": N, "type": "response", "command": "prompt", "success": true}   # ACK ONLY
  ←  {"type":"agent_start"} {"type":"turn_start"} {"type":"message_*"} ...
  ←  {"type":"turn_end", "message": {role, content:[{text}], usage:{...cost}, stopReason}}
  ←  {"type":"agent_end", ...}  ({"type":"auto_retry_*"})?
  ←  {"type":"agent_settled"}                                             # TERMINAL

Rules enforced here:
  - request content field is `message` (not text/prompt/content)
  - {id, success:true} is an ACK, NOT completion
  - completion = agent_settled; assistant text lives in turn_end.message.content[].text
  - ignore extension_ui_request / setWidget lines (feynman emits them)
  - stdin is held OPEN for the life of the worker
  - session reset = {"type":"new_session"} (R7)
  - errors surface as turn_end.message.stopReason=="error" + errorMessage
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from . import config

_IGNORED_EVENTS = {"extension_ui_request", "setWidget"}
_JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL)


@dataclass(slots=True)
class AgentSpec:
    """Declarative agent registry entry (spec §4)."""
    name: str
    runtime: str                      # pi | feynman
    skill: str                        # path to SKILL.md dir
    tools: list[str] = field(default_factory=list)
    lifecycle: str = "pool"
    pool_size: int = 1
    model: str = config.AGENT_MODEL   # PINNED


@dataclass(slots=True)
class TurnUsage:
    tokens_in: int | None = None
    tokens_out: int | None = None
    cache_read: int | None = None
    cache_write: int | None = None
    cost_usd: float | None = None


@dataclass(slots=True)
class RpcResult:
    """Result of one prompt round-trip, collected up to agent_settled."""
    id: int
    text: str                          # concatenated assistant text
    data: Any | None                   # parsed JSON from the terminal fenced block (R3), or None
    usages: list[TurnUsage] = field(default_factory=list)
    stop_reason: str | None = None
    error_message: str | None = None

    @property
    def success(self) -> bool:
        return self.stop_reason != "error"


def extract_json_block(text: str) -> Any | None:
    """R3: the agent's terminal message is a single fenced ```json block."""
    if not text:
        return None
    matches = _JSON_FENCE.findall(text)
    candidate = matches[-1] if matches else text.strip()
    try:
        return json.loads(candidate)
    except (json.JSONDecodeError, TypeError):
        return None


class ProcessDied(RuntimeError):
    pass


class RpcChannel:
    """One agent process. Duck-typed on stdin (write/drain) + stdout (readline)
    so a fake process drives the unit tests without a real runtime."""

    def __init__(self, stdin, stdout, *, proc=None,
                 on_usage: Callable[[TurnUsage], None] | None = None):
        self._stdin = stdin
        self._stdout = stdout
        self._proc = proc
        self._on_usage = on_usage
        self._id = 0
        self._lock = asyncio.Lock()

    async def _write(self, obj: dict) -> None:
        line = (json.dumps(obj) + "\n").encode()
        self._stdin.write(line)
        await self._stdin.drain()

    async def prompt(self, message: str, *, timeout: float = 300.0) -> RpcResult:
        """Send a prompt and collect events by id until agent_settled."""
        async with self._lock:            # one in-flight prompt per channel
            self._id += 1
            req_id = self._id
            await self._write({"id": req_id, "type": "prompt", "message": message})
            return await self._collect(req_id, timeout)

    async def new_session(self) -> None:
        """R7: per-job session reset for pooled workers."""
        async with self._lock:
            await self._write({"type": "new_session"})

    async def _collect(self, req_id: int, timeout: float) -> RpcResult:
        texts: list[str] = []
        usages: list[TurnUsage] = []
        stop_reason: str | None = None
        error_message: str | None = None

        while True:
            raw = await asyncio.wait_for(self._stdout.readline(), timeout)
            if not raw:
                raise ProcessDied("agent stdout closed before agent_settled")
            line = raw.decode().strip() if isinstance(raw, (bytes, bytearray)) else raw.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError:
                continue

            etype = evt.get("type")
            if etype in _IGNORED_EVENTS:            # ignore feynman UI events
                continue
            if etype == "response":                 # {id, success} ACK — not completion
                continue
            if etype == "turn_end":
                msg = evt.get("message") or {}
                if msg.get("role") == "assistant":
                    for block in msg.get("content") or []:
                        if isinstance(block, dict) and block.get("text"):
                            texts.append(block["text"])
                    if msg.get("stopReason") == "error":
                        stop_reason = "error"
                        error_message = msg.get("errorMessage")
                usage = msg.get("usage")
                if usage:
                    tu = TurnUsage(
                        tokens_in=usage.get("input"),
                        tokens_out=usage.get("output"),
                        cache_read=usage.get("cache_read") or usage.get("cacheRead"),
                        cache_write=usage.get("cache_write") or usage.get("cacheWrite"),
                        cost_usd=usage.get("cost"),
                    )
                    usages.append(tu)
                    if self._on_usage:
                        self._on_usage(tu)
            elif etype == "agent_settled":          # TERMINAL
                break

        full = "\n".join(texts)
        return RpcResult(
            id=req_id, text=full, data=extract_json_block(full),
            usages=usages, stop_reason=stop_reason, error_message=error_message,
        )

    async def close(self) -> None:
        try:
            self._stdin.close()
        except Exception:
            pass
        if self._proc is not None:
            try:
                self._proc.terminate()
            except ProcessLookupError:
                pass


class RuntimeLauncher(Protocol):
    async def spawn(self, spec: AgentSpec, worker_id: str) -> RpcChannel: ...


class LocalProcessLauncher:
    """Host subprocess launcher (spec §4 Launcher seam). Uses host ~/.pi & ~/.feynman auth.
    ContainerLauncher (same RpcChannel) is a WIP seam (§12)."""

    def build_command(self, spec: AgentSpec, worker_id: str) -> list[str]:
        cmd = [
            spec.runtime,
            "--model", spec.model,
            "--mode", "rpc",
            "--session-id", worker_id,
            "--skill", spec.skill,
        ]
        if spec.tools:
            cmd += ["--tools", ",".join(spec.tools)]
        return cmd

    async def spawn(self, spec: AgentSpec, worker_id: str,
                    on_usage: Callable[[TurnUsage], None] | None = None) -> RpcChannel:
        cmd = self.build_command(spec, worker_id)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=os.environ.copy(),
        )
        return RpcChannel(proc.stdin, proc.stdout, proc=proc, on_usage=on_usage)
