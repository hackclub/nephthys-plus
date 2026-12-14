import asyncio
import logging
import threading

from nephthys.utils import logging as nlog


def test_log_from_worker_thread_reaches_slack(monkeypatch):
    sent: list[str] = []

    async def fake_heartbeat(text, extra=None):
        sent.append(text)

    monkeypatch.setattr(nlog, "send_heartbeat", fake_heartbeat)
    handler = nlog.SlackHandler(flush_seconds=0.01)
    logger = logging.getLogger("test.threadlog")
    logger.propagate = False
    logger.addHandler(handler)

    async def main():
        logger.error("from the loop")
        await asyncio.to_thread(logger.error, "from a thread")
        await asyncio.sleep(0.1)

    asyncio.run(main())
    assert any("from the loop" in t for t in sent)
    assert any("from a thread" in t for t in sent)


def test_no_loop_ever_is_ignored():
    handler = nlog.SlackHandler()
    logger = logging.getLogger("test.noloop")
    logger.propagate = False
    logger.addHandler(handler)
    t = threading.Thread(target=logger.error, args=("nothing running",))
    t.start()
    t.join()


def _capture(monkeypatch) -> list[tuple[str, list[str]]]:
    sent: list[tuple[str, list[str]]] = []

    async def fake_heartbeat(text, extra=None):
        sent.append((text, list(extra or [])))

    monkeypatch.setattr(nlog, "send_heartbeat", fake_heartbeat)
    return sent


def _logger(name: str, handler: logging.Handler) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.propagate = False
    logger.handlers = [handler]
    return logger


def test_repeats_in_one_window_are_one_post(monkeypatch):
    sent = _capture(monkeypatch)
    handler = nlog.SlackHandler(flush_seconds=0.05)
    logger = _logger("test.burst", handler)

    async def main():
        for ticket in (101, 102, 103):
            logger.error("Failed to close ticket %d for U0123456789", ticket)
        logger.warning("Something else happened")
        await asyncio.sleep(0.2)

    asyncio.run(main())
    assert len(sent) == 1
    text, _ = sent[0]
    assert "×3" in text
    assert "Something else happened" in text
    assert text.startswith("*4 log messages*")


def test_repeats_after_a_post_are_held_then_counted(monkeypatch):
    sent = _capture(monkeypatch)
    handler = nlog.SlackHandler(flush_seconds=0.02, cooldown_seconds=0.15)
    logger = _logger("test.cooldown", handler)

    def fail(seconds: int):
        logger.error("Timed out after %ds", seconds)

    async def main():
        fail(30)
        await asyncio.sleep(0.06)
        # Within the cooldown: counted, not posted
        fail(31)
        fail(32)
        await asyncio.sleep(0.06)
        assert len(sent) == 1
        # After the cooldown the held repeats ride along with the next post
        await asyncio.sleep(0.1)
        fail(33)
        await asyncio.sleep(0.06)

    asyncio.run(main())
    assert len(sent) == 2
    assert "2 more since last time" in sent[1][0]


def test_held_repeats_are_reported_when_the_cooldown_ends(monkeypatch):
    sent = _capture(monkeypatch)
    handler = nlog.SlackHandler(flush_seconds=0.02, cooldown_seconds=0.1)
    logger = _logger("test.expiry", handler)

    def fail(attempt: int):
        logger.error("Database unreachable (attempt %d)", attempt)

    async def main():
        fail(1)
        await asyncio.sleep(0.05)
        fail(2)
        # Nothing else is logged; the handler reports the repeat by itself
        await asyncio.sleep(1.3)

    asyncio.run(main())
    assert len(sent) == 2
    assert "1 more since last time" in sent[1][0]


def test_error_key_ignores_ids_and_numbers():
    a = nlog.error_key("x", "Ticket 12 failed for U0123456789 at 1712.5", False)
    b = nlog.error_key("x", "Ticket 99 failed for U0ABCDEFGHI at 1800.1", False)
    assert a == b
    assert nlog.error_key("x", "anything", True) == ("x", None, None, None)


def _pinged(extra: list[str]) -> bool:
    return any("cc <@" in e for e in extra)


def test_each_error_pings_at_most_max_pings_times(monkeypatch):
    sent = _capture(monkeypatch)
    monkeypatch.setattr(nlog.env, "slack_maintainer_id", "U_MAINT")
    handler = nlog.SlackHandler(
        flush_seconds=0.02, cooldown_seconds=0.05, max_pings=2, ping_reset_seconds=0
    )
    logger = _logger("test.pingcap", handler)

    async def main():
        # The same error, posted again after each cooldown
        for attempt in range(4):
            logger.error("Webhook failed (attempt %d)", attempt)
            await asyncio.sleep(0.1)
        # A different error still pings
        logger.error("Something new broke")
        await asyncio.sleep(0.1)

    asyncio.run(main())
    assert [_pinged(extra) for _, extra in sent] == [True, True, False, False, True]


def test_ping_count_starts_over_after_the_reset_window(monkeypatch):
    sent = _capture(monkeypatch)
    monkeypatch.setattr(nlog.env, "slack_maintainer_id", "U_MAINT")
    handler = nlog.SlackHandler(
        flush_seconds=0.02, cooldown_seconds=0.05, max_pings=1, ping_reset_seconds=0.3
    )
    logger = _logger("test.pingreset", handler)

    def fail(attempt: int):
        logger.error("Webhook failed (attempt %d)", attempt)

    async def main():
        # Posts at about 0, 0.1 and 0.2s fall in the first window; 0.4s is past it
        for attempt in range(3):
            fail(attempt)
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.1)
        fail(3)
        await asyncio.sleep(0.1)

    asyncio.run(main())
    assert [_pinged(extra) for _, extra in sent] == [True, False, False, True]


def test_warnings_never_ping_or_use_up_pings(monkeypatch):
    sent = _capture(monkeypatch)
    monkeypatch.setattr(nlog.env, "slack_maintainer_id", "U_MAINT")
    handler = nlog.SlackHandler(flush_seconds=0.02, cooldown_seconds=0.05, max_pings=1)
    logger = _logger("test.pingwarn", handler)

    async def main():
        logger.warning("Disk filling up")
        await asyncio.sleep(0.1)
        logger.error("Disk filling up")
        await asyncio.sleep(0.1)

    asyncio.run(main())
    assert [_pinged(extra) for _, extra in sent] == [False, True]


def test_same_message_with_different_exceptions_are_separate(monkeypatch):
    sent = _capture(monkeypatch)
    handler = nlog.SlackHandler(flush_seconds=0.05)
    logger = _logger("test.exctype", handler)

    async def main():
        for exc in (KeyError("a"), KeyError("b"), TimeoutError()):
            try:
                raise exc
            except Exception:
                logger.exception("Event handler failed")
        await asyncio.sleep(0.2)

    asyncio.run(main())
    assert len(sent) == 1
    text, _ = sent[0]
    assert text.count("Event handler failed") == 2
    assert "×2" in text


def test_summary_off_drops_lone_held_repeats(monkeypatch):
    sent = _capture(monkeypatch)
    handler = nlog.SlackHandler(flush_seconds=0.02, cooldown_seconds=0.1, summary=False)
    logger = _logger("test.nosummary", handler)

    def fail(attempt: int):
        logger.error("Database unreachable (attempt %d)", attempt)

    async def main():
        fail(1)
        await asyncio.sleep(0.05)
        fail(2)
        await asyncio.sleep(1.3)
        # The held repeat still shows on the error's next post
        fail(3)
        await asyncio.sleep(0.06)

    asyncio.run(main())
    assert len(sent) == 2
    assert "1 more since last time" in sent[1][0]
