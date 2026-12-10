from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from config import load_config
from core.events import EventBus
from core.plugin import Plugin, PluginContext, PluginError
from core.runtime import build_runtime
from core.services import ServiceError, ServiceRegistry


class ScopedPlugin(Plugin):
    id = "scoped"
    provides = ("scoped",)

    def setup(self, ctx):
        ctx.register_service("scoped", object())
        ctx.events.on("scoped.event", lambda event: None)
        ctx.meta.register("scoped", lambda: "ok")


_EXTERNAL = """
from core.plugin import Plugin

class External(Plugin):
    id = "external"
    provides = ("external",)

    def setup(self, ctx):
        ctx.register_service("external", object())
"""


def test_foreign_service_requires_declaration(tmp_path: Path) -> None:
    class Snoop(Plugin):
        id = "snoop"

        def setup(self, ctx: PluginContext) -> None:
            ctx.require("scoped")

    runtime = build_runtime(
        load_config(data_dir=tmp_path), plugins=[ScopedPlugin(), Snoop()]
    )
    with pytest.raises(PluginError):
        runtime.start()
    assert runtime.started is False


def test_declared_soft_dependency_allows_access(tmp_path: Path) -> None:
    seen: list[object] = []

    class Snoop(Plugin):
        id = "snoop"
        optional_requires = ("scoped",)

        def setup(self, ctx: PluginContext) -> None:
            seen.append(ctx.require("scoped"))

    runtime = build_runtime(
        load_config(data_dir=tmp_path), plugins=[ScopedPlugin(), Snoop()]
    )
    runtime.start()
    try:
        assert runtime.plugins.order.index("scoped") < runtime.plugins.order.index(
            "snoop"
        )
        assert seen == [runtime.services.require("scoped")]
    finally:
        runtime.stop()


def test_service_registry_ownership_and_calls() -> None:
    registry = ServiceRegistry()
    registry.register("llm", object(), plugin_id="<injected>")
    real = object()
    registry.register("llm", real, plugin_id="llm")
    assert registry.get("llm") is real
    with pytest.raises(ServiceError):
        registry.register("llm", object(), plugin_id="other")

    class Facade:
        def ping(self) -> str:
            return "pong"

        def _secret(self) -> str:  # pragma: no cover - must stay unreachable
            return "nope"

    registry.register("svc", Facade(), plugin_id="plug")
    assert registry.call("svc", "ping") == "pong"
    with pytest.raises(ServiceError):
        registry.call("svc", "_secret")
    assert registry.remove_plugin("plug") == ["svc"]
    assert registry.get("svc") is None


def test_event_bus_drops_subscriptions_physically() -> None:
    bus = EventBus()
    subs = [bus.on("x", lambda event: None, plugin_id="p") for _ in range(3)]
    bus.on("*", lambda event: None, plugin_id="p")
    remaining = bus.on("x", lambda event: None, plugin_id="q")
    assert bus.handler_count("x") == 5

    bus.remove_plugin("p")
    assert bus.handler_count("x") == 1
    assert all(not sub.active for sub in subs)

    remaining.cancel()
    assert bus.handler_count() == 0
    assert not bus._handlers


def _write_external(path: Path, body: str = _EXTERNAL) -> Path:
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


def test_hot_plug_unload_and_reload(tmp_path: Path) -> None:
    plugin_file = _write_external(tmp_path / "ext_plugin.py")
    runtime = build_runtime(load_config(data_dir=tmp_path))
    runtime.start()
    try:
        loaded = runtime.load_plugin(str(plugin_file))
        assert loaded.id == "external"
        assert runtime.services.owner("external") == "external"
        assert "external" in runtime.plugins.loaded

        class Dependent(Plugin):
            id = "dependent"
            requires = ("external",)

            def setup(self, ctx: PluginContext) -> None:
                pass

        runtime.add_plugin(Dependent())
        assert runtime.plugins.loaded[-1] == "dependent"

        with pytest.raises(PluginError):
            runtime.unload_plugin("external")

        removed = runtime.unload_plugin("external", cascade=True)
        assert removed == ["dependent", "external"]
        assert "external" not in runtime.services

        runtime.load_plugin(str(plugin_file))
        assert runtime.reload_plugin("external").id == "external"
    finally:
        runtime.stop()


def test_dynamic_load_validates_dependencies(tmp_path: Path) -> None:
    runtime = build_runtime(load_config(data_dir=tmp_path))
    runtime.start()

    class Orphan(Plugin):
        id = "orphan"
        requires = ("missing",)

    try:
        with pytest.raises(PluginError):
            runtime.load_plugin(Orphan())
        assert "orphan" not in runtime.plugins.loaded
    finally:
        runtime.stop()


def test_missing_optional_dependency(tmp_path: Path) -> None:
    class Soft(Plugin):
        id = "soft"
        optional_requires = ("absent",)
        provides = ("soft",)

        def setup(self, ctx: PluginContext) -> None:
            ctx.register_service("soft", "available")

    runtime = build_runtime(load_config(data_dir=tmp_path), plugins=[Soft()])
    runtime.start()
    try:
        assert runtime.services.require("soft") == "available"
    finally:
        runtime.stop()


def test_context_cleanup_removes_owned_services_and_events(tmp_path):
    runtime = build_runtime(load_config(data_dir=tmp_path), plugins=[ScopedPlugin()])
    runtime.start()
    assert runtime.bus.handler_count("scoped.event") == 1
    runtime.stop()
    assert runtime.services.get("scoped") is None
    assert runtime.bus.handler_count("scoped.event") == 0
