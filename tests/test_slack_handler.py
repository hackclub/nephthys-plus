import asyncio
import logging
import threading

from nephthys.utils import logging as nlog


def test_log_from_worker_thread_reaches_slack(monkeypatch):
    sent: list[str] = []

    async def fake_heartbeat(text, extra=None):
        sent.append(text)

    monkeypatch.setattr(nlog, "send_heartbeat", fake_heartbeat)
    handler = nlog.SlackHandler()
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
