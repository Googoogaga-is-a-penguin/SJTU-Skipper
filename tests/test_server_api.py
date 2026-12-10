from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from config import AppConfig
from core.runtime import build_runtime
from plugins.builtin import builtin_plugins
from ui.server import create_app


def _make_client(tmp_path: Path) -> tuple[TestClient, object]:
    cfg = AppConfig(data_dir=tmp_path)
    rt = build_runtime(cfg, plugins=builtin_plugins(cfg))
    rt.start()
    app = create_app(rt)
    return TestClient(app), rt


def test_bootstrap_settings_llm_learning_preferences_and_files(tmp_path: Path) -> None:
    client, rt = _make_client(tmp_path)
    try:
        assert client.get("/api/health").json()["ok"] is True

        boot = client.get("/api/bootstrap")
        assert boot.status_code == 200
        boot_data = boot.json()
        assert "plugins" in boot_data
        assert "teaching" not in boot_data["plugins"]
        assert "conversation" not in boot_data["plugins"]
        pool_ids = {pool["id"] for pool in boot_data["pools"]}
        assert {"stt", "download"}.issubset(pool_ids)

        # Settings (including dynamic pool.* quotas)
        settings_resp = client.get("/api/settings")
        assert settings_resp.status_code == 200
        settings_data = settings_resp.json()
        assert "groups" in settings_data
        assert "values" in settings_data

        # Learning CRUD
        created_learning = client.post(
            "/api/learning",
            json={
                "topic": "Linear Algebra",
                "level": "proficient",
                "evidence": "quiz 100",
            },
        )
        assert created_learning.status_code == 200
        rec_id = created_learning.json()["id"]
        assert len(client.get("/api/learning?q=Linear").json()) == 1
        assert client.delete(f"/api/learning/{rec_id}").status_code == 200

        # Preferences CRUD
        created_pref = client.post(
            "/api/preferences",
            json={"scope": "notes", "text": "Keep proofs concise."},
        )
        assert created_pref.status_code == 200
        assert created_pref.json()["ok"] is True
        prefs = client.get("/api/preferences").json()
        matched = [
            item
            for item in prefs["confirmed"]
            if item["text"] == "Keep proofs concise."
        ]
        assert len(matched) == 1
        pref_id = matched[0]["id"]
        assert client.delete(f"/api/preferences/{pref_id}").status_code == 200

        # Scheduler state & file path traversal protection
        sched = client.get("/api/scheduler/state")
        assert sched.status_code == 200
        assert client.get("/api/files/cls1/prepare/../../etc/passwd").status_code == 404
    finally:
        rt.stop()
