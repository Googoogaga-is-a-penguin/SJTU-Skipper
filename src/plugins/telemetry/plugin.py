from __future__ import annotations

from core.events import Event
from core.plugin import Plugin, PluginContext
from core.settings_spec import SettingsSpec, SettingType

from .config import TelemetryConfig, parse_headers
from .service import TelemetryService

_ENABLED = ("telemetry.enabled", (True,))
_SETTINGS = (
    SettingsSpec(
        "telemetry.enabled",
        "启用 OpenTelemetry",
        SettingType.BOOL,
        default=False,
        group="OpenTelemetry",
        order=1,
    ),
    SettingsSpec(
        "telemetry.endpoint",
        "OTLP HTTP 端点",
        SettingType.STRING,
        default="http://127.0.0.1:4318",
        group="OpenTelemetry",
        section="提供方",
        visible_when=_ENABLED,
        order=2,
    ),
    SettingsSpec(
        "telemetry.service_name",
        "服务名称",
        SettingType.STRING,
        default="sjtu-skipper",
        group="OpenTelemetry",
        section="提供方",
        visible_when=_ENABLED,
        order=5,
    ),
    SettingsSpec(
        "telemetry.headers",
        "OTLP 请求头",
        SettingType.STRING,
        default="",
        description="JSON 对象或逗号分隔的 Key=Value",
        group="OpenTelemetry",
        section="提供方",
        visible_when=_ENABLED,
        order=3,
    ),
    SettingsSpec(
        "telemetry.traces_enabled",
        "导出 Traces",
        SettingType.BOOL,
        default=True,
        group="OpenTelemetry",
        section="数据导出",
        visible_when=_ENABLED,
        order=10,
    ),
    SettingsSpec(
        "telemetry.metrics_enabled",
        "导出 Metrics",
        SettingType.BOOL,
        default=True,
        group="OpenTelemetry",
        section="数据导出",
        visible_when=_ENABLED,
        order=20,
    ),
    SettingsSpec(
        "telemetry.logs_enabled",
        "导出 Logs",
        SettingType.BOOL,
        default=False,
        group="OpenTelemetry",
        section="数据导出",
        visible_when=_ENABLED,
        order=30,
    ),
    SettingsSpec(
        "telemetry.export_interval_seconds",
        "指标导出间隔（秒）",
        SettingType.INT,
        default=30,
        group="OpenTelemetry",
        section="数据导出",
        visible_when=_ENABLED,
        order=40,
    ),
)


class TelemetryPlugin(Plugin):
    id = "telemetry"
    requires = ("settings",)
    provides = ("telemetry",)

    def __init__(self) -> None:
        self._service = TelemetryService()

    def setup(self, ctx: PluginContext) -> None:
        self._settings = ctx.require("settings")
        for spec in _SETTINGS:
            self._settings.register(spec, plugin_id=self.id)
        ctx.register_service("telemetry", self._service)
        self._subscription = ctx.events.on(
            "settings.changed", self._on_settings_changed
        )
        self._service.reconfigure(self._read_config())

    def _read_config(self) -> TelemetryConfig:
        get = self._settings.get
        return TelemetryConfig(
            enabled=get("telemetry.enabled"),
            endpoint=get("telemetry.endpoint"),
            service_name=get("telemetry.service_name"),
            headers=parse_headers(get("telemetry.headers")),
            traces=get("telemetry.traces_enabled"),
            metrics=get("telemetry.metrics_enabled"),
            logs=get("telemetry.logs_enabled"),
            export_interval_seconds=get("telemetry.export_interval_seconds"),
        )

    def _on_settings_changed(self, event: Event) -> None:
        if event.get("key", "").startswith("telemetry."):
            self._service.reconfigure(self._read_config())

    def teardown(self) -> None:
        self._subscription.cancel()
        self._settings.unregister(plugin_id=self.id)
        self._service.shutdown()
