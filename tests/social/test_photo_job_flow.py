"""One photo job through both servers and the runner: schedule, hide, fail, offer again."""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

import servers.gbp.gbp_client as gbp_client
import shared.runtime_config as runtime_config
from shared import approval_store, media_queue
from shared.errors import AdsMcpError
from shared.models import ToolRequest
from tests.fake_s3 import fake_s3  # noqa: F401  (fixture)
from tests.service_import import load_service_module

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "social_profiles" / "rnr-electrician.json"
NOW = datetime(2026, 11, 12, 16, 0, tzinfo=timezone.utc)
SLOT = datetime(2026, 11, 20, 3, 0, tzinfo=timezone.utc)
LINK = "https://www.rnrelectrician.com/?utm_source=gbp&utm_medium=social&utm_campaign=job-posts"


def _runner():
    spec = importlib.util.spec_from_file_location("run_scheduled_social", ROOT / "scripts" / "run-scheduled-social.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _req(payload=None, approval_id=None):
    return ToolRequest(businessKey="rnr-electrician", approvalId=approval_id, dryRun=approval_id is None,
                       payload=payload or {})


def test_failed_post_is_offered_again(fake_s3, social_profile_dir, monkeypatch, tmp_path):
    folder = tmp_path / "Ready"
    folder.mkdir()
    photo = folder / "PXL_20260425_002948011.jpg"
    Image.new("RGB", (1200, 900), "red").save(photo)
    profile = {**json.loads(FIXTURE.read_text(encoding="utf-8")), "readyFolder": str(folder)}
    (social_profile_dir / "rnr-electrician.json").write_text(json.dumps(profile), encoding="utf-8")
    monkeypatch.setattr(approval_store, "_MEMORY_APPROVAL_STORE", approval_store.InMemoryApprovalStore())
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    gbp = load_service_module("gbp", "tools.photo_post")
    monkeypatch.setattr(gbp, "_now", lambda: NOW)
    social = load_service_module("social", "tools.jobs")

    def scan():
        return social.find_new_jobs(_req(), None)["data"]["jobs"]

    [job] = scan()
    payload = {"filePath": str(photo), "jobFiles": [str(photo)], "jobKey": job["jobKey"], "link": LINK,
               "scheduledTime": SLOT.isoformat(), "summary": "Panel upgrade done right\nClean, labeled wiring."}
    dry = gbp.schedule_photo_post(_req(payload), None)
    assert gbp.schedule_photo_post(_req(payload, dry["approvalId"]), None)["executed"]
    assert scan() == []

    posted = []

    def rejected(config, **kw):
        posted.append(kw["summary"])
        raise AdsMcpError(status_code=502, error_code="UPSTREAM_ERROR", message="GBP v4 API error: 400", retryable=False)

    monkeypatch.setattr(runtime_config, "load_platform_runtime_config", lambda **kw: {})
    monkeypatch.setattr(gbp_client, "create_post", rejected)
    runner = _runner()
    counts = runner.run_once(now=SLOT + timedelta(minutes=5), publishers={"gbp": runner.publish_gbp_entry})

    assert counts["failed"] == 1 and len(media_queue.list_entries(states=("failed",))) == 1
    assert posted == ["Panel upgrade done right\nClean, labeled wiring.\n\nLearn more: " + LINK]
    [again] = scan()
    assert again["jobKey"] == job["jobKey"] and again["missingPlatforms"] == ["gbp"]
    assert gbp.schedule_photo_post(_req(payload), None)["approvalId"]
