from lutron_mqtt.lutron import LutronClient


class Spy:
    def __init__(self):
        self.data = []

    def write(self, b):
        self.data.append(b.decode())


def _client(**kw):
    c = LutronClient("h", "user", "pass", on_event=kw.pop("on_event", None), **kw)
    c._writer = Spy()
    return c


def _login(c):
    c.feed("\r\n\r\nlogin: ")
    c.feed("password: ")
    c.feed("GNET> ")


def test_login_handshake():
    c = _client()
    c.feed("\r\n\r\nlogin: ")
    assert c._writer.data == ["user\r\n"]
    c.feed("password: ")
    assert c._writer.data == ["user\r\n", "pass\r\n"]
    assert not c._logged_in
    c.feed("GNET> ")
    assert c._logged_in and c._ready


def test_status_callback_on_login():
    ups = []
    c = _client(on_status=ups.append)
    _login(c)
    assert ups == [True]


def test_ready_queries_pump_one_at_a_time():
    events = []
    c = _client(on_event=events.append)
    queries = ["?OUTPUT,1,1", "?OUTPUT,2,1", "?SYSVAR,3,1"]
    c.on_ready = lambda: c.send_many(queries)
    _login(c)                                   # login -> on_ready enqueues 3 -> first goes out
    assert c._writer.data[-1] == "?OUTPUT,1,1\r\n" and not c._ready
    c.feed("~OUTPUT,1,1,100\r\nGNET> ")         # a response then the ready prompt -> second goes out
    assert {"type": "output", "id": "1", "level": 100.0} in events
    assert c._writer.data[-1] == "?OUTPUT,2,1\r\n"
    c.feed("GNET> ")
    assert c._writer.data[-1] == "?SYSVAR,3,1\r\n"
    c.feed("GNET> ")                            # queue drained -> ready for an immediate send
    assert c._ready
    c.send("#OUTPUT,1,1,0")
    assert c._writer.data[-1] == "#OUTPUT,1,1,0\r\n" and not c._ready


def test_unsolicited_event_does_not_change_ready():
    events = []
    c = _client(on_event=events.append)
    _login(c)
    assert c._ready
    c.feed("~DEVICE,8,1,3\r\n")                  # someone pressed a physical button (no prompt follows)
    assert {"type": "button", "id": "8", "button": "1", "action": "press"} in events
    assert c._ready


def test_partial_lines_across_feeds():
    events = []
    c = _client(on_event=events.append)
    _login(c)
    c.feed("~OUTPUT,165,")
    c.feed("1,50\r\n")
    assert {"type": "output", "id": "165", "level": 50.0} in events


def test_prompt_and_lines_in_one_chunk():
    events = []
    c = _client(on_event=events.append)
    c.feed("login: ")
    c.feed("password: ")
    c.feed("GNET> ~OUTPUT,1,1,10\r\n~OUTPUT,2,1,20\r\nGNET> ")
    assert {"type": "output", "id": "1", "level": 10.0} in events
    assert {"type": "output", "id": "2", "level": 20.0} in events
    assert c._logged_in and c._ready


# ---------------------------------------------------------------- the socket loop, against a fake repeater
import asyncio


async def fake_repeater(logins):
    """A repeater on a local port that takes any login; `logins` gets one entry per session logged in."""
    async def handle(reader, writer):
        try:
            writer.write(b"\r\nlogin: ")
            await reader.readline()
            writer.write(b"password: ")
            await reader.readline()
            logins.append(1)
            writer.write(b"\r\nGNET> ")
            while await reader.readline():
                writer.write(b"GNET> ")
        except ConnectionError:
            pass
        finally:
            writer.close()
    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


async def until(cond, seconds=3.0):
    for _ in range(int(seconds / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timed out")


def _two_runs(end):
    """Run the client twice, ending each run with `end(client, task)`; → (logins, status changes)."""
    async def scenario():
        logins, ups = [], []
        server, port = await fake_repeater(logins)
        c = LutronClient("127.0.0.1", "user", "pass", on_status=ups.append, port=port, reconnect=0.01)
        for n in (1, 2):
            task = asyncio.create_task(c.run())
            await until(lambda: len(logins) == n and c._logged_in)
            await end(c, task)
            await asyncio.gather(task, return_exceptions=True)
        server.close()
        return logins, ups
    return asyncio.run(scenario())


def test_run_again_after_stop_logs_in_again():
    async def end(c, task):
        await c.stop()
    logins, ups = _two_runs(end)
    assert len(logins) == 2                      # it used to stay stopped for good after the first stop()
    assert ups == [True, False, True, False]


def test_run_again_after_cancel_logs_in_again():
    async def end(c, task):
        task.cancel()                            # mid-session: its login state must not survive into the next
    logins, ups = _two_runs(end)
    assert len(logins) == 2
    assert ups == [True, False, True, False]
