from callbacks import CompositeNodeLogger, FileLogger, NodeLogger
from graph_nodes.utilities import get_node_logger


def test_get_node_logger_returns_none_without_callbacks():
    assert get_node_logger({}) is None


def test_get_node_logger_returns_single_logger():
    logger = NodeLogger()

    resolved = get_node_logger({"callbacks": [logger]})

    assert resolved is logger


def test_get_node_logger_returns_composite_for_multiple_loggers(tmp_path):
    file_logger = FileLogger(str(tmp_path / "agent.log"))
    console_logger = NodeLogger()

    resolved = get_node_logger({"callbacks": [console_logger, file_logger]})

    assert isinstance(resolved, CompositeNodeLogger)
    assert resolved.loggers == [console_logger, file_logger]
