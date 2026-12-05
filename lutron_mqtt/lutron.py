"""The connection to the RadioRA2 main repeater (telnet integration access point, port 23).

It logs in, keeps one command in flight at a time (the repeater prompts `GNET>`/`QNET>` when it's
ready for the next), parses responses with protocol.parse_line and hands them to a callback, and
reconnects on its own. The byte handling is in `feed()`, driven by the socket loop in `run()`, so it
can be tested by feeding it the bytes a repeater would send and watching what it writes back.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque

from . import protocol

log = logging.getLogger("lutron")

PROMPTS = ("GNET>", "QNET>")
PORT = 23


class LutronClient:
    def __init__(self, host, username, password, on_event=None, on_ready=None, on_status=None,
                 reconnect=2.0, port=PORT):
        self.host, self.port, self.username, self.password = host, port, username, password
        self.on_event = on_event      # (event dict from protocol.parse_line)
        self.on_ready = on_ready      # () once per login: a good moment to query initial state
        self.on_status = on_status    # (bool): the repeater link came up / went down
        self.reconnect = reconnect
        self._writer: asyncio.StreamWriter | None = None
        self._queue: deque[str] = deque()
        self._buf = ""
        self._logged_in = False
        self._ready = False
        self._sent_user = False
        self._sent_pass = False
        self._up = False
        self._stop = False

    # ------------------------------------------------------------------ sending
    def send(self, command: str) -> None:
        """Queue a command; it goes out when the repeater is ready for it (one at a time)."""
        if self._ready and self._writer is not None:
            self._ready = False
            self._write_raw(command + "\r\n")
        else:
            self._queue.append(command)

    def send_many(self, commands) -> None:
        for c in commands:
            self.send(c)

    def _write_raw(self, text: str) -> None:
        if self._writer is not None:
            self._writer.write(text.encode())

    # ------------------------------------------------------------------ receiving (testable)
    def feed(self, text: str) -> None:
        """Consume bytes from the repeater: handle the login handshake, the ready prompt (which pumps
        the next queued command) and response lines."""
        self._buf += text
        progressed = True
        while progressed:
            progressed = False
            if not self._logged_in and self._try_login():
                progressed = True
                continue
            if self._try_prompt():
                progressed = True
                continue
            idx = self._buf.find("\n")
            if idx >= 0:
                line = self._buf[:idx].strip("\r\n ")
                self._buf = self._buf[idx + 1:]
                progressed = True
                if line:
                    self._handle_line(line)

    def _try_login(self) -> bool:
        if not self._sent_user:
            i = self._buf.find("login:")
            if i >= 0:
                self._buf = self._buf[i + len("login:"):]
                self._sent_user = True
                self._write_raw(self.username + "\r\n")
                return True
        if not self._sent_pass:
            i = self._buf.find("password:")
            if i >= 0:
                self._buf = self._buf[i + len("password:"):]
                self._sent_pass = True
                self._write_raw(self.password + "\r\n")
                return True
        return False

    def _try_prompt(self) -> bool:
        stripped = self._buf.lstrip()
        for p in PROMPTS:
            if stripped.startswith(p):
                end = self._buf.find(p) + len(p)
                if end < len(self._buf) and self._buf[end] == " ":
                    end += 1
                self._buf = self._buf[end:]
                self._on_prompt()
                return True
        return False

    def _on_prompt(self) -> None:
        if not self._logged_in:
            self._logged_in = True
            self._set_up(True)
            if self.on_ready:
                self.on_ready()
        # ready for the next command: send it now, or mark ready for an immediate future send
        if self._queue:
            self._ready = False
            self._write_raw(self._queue.popleft() + "\r\n")
        else:
            self._ready = True

    def _handle_line(self, line: str) -> None:
        ev = protocol.parse_line(line)
        if ev and self.on_event:
            self.on_event(ev)

    def _set_up(self, up: bool) -> None:
        if up != self._up:
            self._up = up
            if self.on_status:
                self.on_status(up)

    def _reset(self) -> None:
        self._buf = ""
        self._queue.clear()
        self._logged_in = self._ready = self._sent_user = self._sent_pass = False
        self._writer = None

    # ------------------------------------------------------------------ socket loop
    async def run(self) -> None:
        """Hold a session with the repeater, reconnecting on its own, until stop() or cancellation.
        It can be started again afterwards (the bridge does, for every broker connection): each run
        begins clean, and one that ends – also by being cancelled mid-session – leaves nothing behind."""
        self._stop = False
        try:
            while not self._stop:
                try:
                    await self._run_once()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.warning("repeater connection: %s", e)
                self._set_up(False)
                self._reset()
                if self._stop:
                    break
                await asyncio.sleep(self.reconnect)
        finally:
            self._set_up(False)
            self._reset()

    async def _run_once(self) -> None:
        log.info("connecting to repeater %s:%d", self.host, self.port)
        reader, writer = await asyncio.open_connection(self.host, self.port)
        self._writer = writer
        try:
            while not self._stop:
                data = await reader.read(4096)
                if not data:
                    break
                self.feed(data.decode(errors="replace"))
                await writer.drain()
        finally:
            writer.close()

    async def stop(self) -> None:
        """End the current run(): it closes the connection and returns. A later run() starts afresh."""
        self._stop = True
        if self._writer is not None:
            self._writer.close()
