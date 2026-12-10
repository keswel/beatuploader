"""The desktop log file is something producers may share, so request URLs
(some are credentials, like pre-signed upload links) must not reach it."""

import logging

import httpx

from app import desktop


def test_request_urls_stay_out_of_the_log_file(tmp_path) -> None:
    root = logging.getLogger()
    before_handlers, before_level = list(root.handlers), root.level
    before_levels = {n: logging.getLogger(n).level for n in desktop._URL_LOGGERS}
    try:
        desktop._configure_logging(tmp_path)

        signed = "https://bucket.s3.amazonaws.com/a.wav?X-Amz-Security-Token=SECRET&X-Amz-Signature=SIG"
        transport = httpx.MockTransport(lambda request: httpx.Response(200))
        with httpx.Client(transport=transport) as client:
            client.put(signed, content=b"x")
        logging.getLogger("httpx").warning("a real httpx warning")
        logging.getLogger("app.services.jobs").info("app info still logged")
        for h in root.handlers:
            h.flush()

        text = (tmp_path / "logs" / "backend.log").read_text(encoding="utf-8")
        assert "SECRET" not in text and "X-Amz-Signature" not in text
        assert "a real httpx warning" in text
        assert "app info still logged" in text
    finally:
        for h in root.handlers:
            if h not in before_handlers:
                root.removeHandler(h)
                h.close()
        root.setLevel(before_level)
        for n, level in before_levels.items():
            logging.getLogger(n).setLevel(level)
