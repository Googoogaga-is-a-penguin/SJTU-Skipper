import pytest

from plugins.notes.pipeline import NotesPipeline
from plugins.reader import ReaderPlugin
from tests.support import FakeSettings, plugin_context
from tests.test_note_worker import WritingAgent


@pytest.fixture
def reader(tmp_path):
    plugin = ReaderPlugin()
    ctx = plugin_context(tmp_path, "reader")
    plugin.setup(ctx)
    try:
        yield ctx.require("reader")
    finally:
        plugin.teardown()


@pytest.fixture
def note_env(tmp_path):
    settings = FakeSettings({"notes.review_enabled": False})
    agent = WritingAgent()
    ctx = plugin_context(
        tmp_path, "notes", services={"settings": settings, "agent": agent}
    )
    pipeline = NotesPipeline()
    pipeline.setup(ctx)
    try:
        yield pipeline, ctx, agent, settings
    finally:
        pipeline.teardown()
