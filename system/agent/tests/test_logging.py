import json
import logging

from innova_agent.logging_setup import JsonFormatter, configure_logging, scrub


def test_scrub_masks_email_addresses() -> None:
    assert scrub("from ordini@alfa-componenti.example failed") == "from <email> failed"


def test_json_formatter_includes_extras_and_scrubs() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "mail to a.b@c.example", None, None)
    record.job_id = 7
    payload = json.loads(JsonFormatter().format(record))
    assert payload["msg"] == "mail to <email>"
    assert payload["job_id"] == 7
    assert payload["level"] == "INFO"


def test_json_formatter_scrubs_exceptions() -> None:
    try:
        raise ValueError("bad sender x@y.example")
    except ValueError:
        import sys

        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "boom", None, sys.exc_info())
    payload = json.loads(JsonFormatter().format(record))
    assert "x@y.example" not in payload["exc"]


def test_configure_logging_sets_json_handler() -> None:
    configure_logging("WARNING")
    root = logging.getLogger()
    assert root.level == logging.WARNING
    assert isinstance(root.handlers[0].formatter, JsonFormatter)


def test_the_anthropic_sdk_logger_stays_quiet_at_debug() -> None:
    """The SDK logs request bodies at debug level: `LOG_LEVEL=DEBUG` must not turn that on."""
    configure_logging("DEBUG")
    assert logging.getLogger().level == logging.DEBUG
    assert logging.getLogger("anthropic").getEffectiveLevel() == logging.WARNING
    assert logging.getLogger("anthropic._base_client").getEffectiveLevel() == logging.WARNING


def test_string_extras_are_scrubbed() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "m", None, None)
    record.sender = "ordini@alfa.example"
    assert json.loads(JsonFormatter().format(record))["sender"] == "<email>"


def test_json_formatter_scrubs_nested_extras() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "done", None, None)
    record.details = {"to": ["a@b.example", {"cc": "c@d.example"}], "n": 3}
    record.path = __import__("pathlib").Path("/data/x@y.example")
    payload = json.loads(JsonFormatter().format(record))
    assert payload["details"] == {"to": ["<email>", {"cc": "<email>"}], "n": 3}
    assert "x@y.example" not in payload["path"]
