"""Unit tests for rotating file logging and Streamlit rerun safety."""

import logging

import utils.logger as logger_mod


def test_setup_logging_attaches_file_handler_once_even_with_existing_handlers(tmp_path, monkeypatch):
    log_dir = tmp_path / "logs"
    log_file = log_dir / "rbi_rag.log"
    monkeypatch.setattr(logger_mod, "LOG_DIR", log_dir)
    monkeypatch.setattr(logger_mod, "LOG_FILE", log_file)

    root = logging.getLogger()
    orig_handlers = list(root.handlers)
    orig_level = root.level
    try:
        root.handlers.clear()
        # Simulate Streamlit attaching its own handler before setup_logging runs
        streamlit_handler = logging.NullHandler()
        root.addHandler(streamlit_handler)

        logger_mod.setup_logging(level="INFO")
        logger_mod.setup_logging(level="INFO")

        file_handlers = [h for h in root.handlers if getattr(h, "_rbi_rag_file", False)]
        assert len(file_handlers) == 1

        logging.getLogger("app.streamlit_app").info("test streamlit query event")
        for h in file_handlers:
            h.flush()
            h.close()

        assert log_file.exists()
        assert "test streamlit query event" in log_file.read_text(encoding="utf-8")
        assert logging.getLogger("httpx").level == logging.WARNING
        assert logging.getLogger("qdrant_client").level == logging.WARNING
    finally:
        for h in list(root.handlers):
            if getattr(h, "_rbi_rag_file", False):
                h.close()
        root.handlers[:] = orig_handlers
        root.setLevel(orig_level)
