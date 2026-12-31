"""One demo-client photo job through every server to three platforms, then the runner."""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from shared import approval_store, media_queue
from shared.models import ToolRequest
from tests.fake_s3 import fake_s3  # noqa: F401  (fixture)
from tests.service_import import load_service_module

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 12, 16, 0, tzinfo=timezone.utc)  # 08:00 PST
SLOT = "2026-11-19T19:00:00"  # Pacific -> 2026-11-20T03:00:00Z
DUE = datetime(2026, 11, 20, 3, 5, tzinfo=timezone.utc)
GBP_TEXT = "Leaky valve replaced\nNew shutoff valve, no more drips."
GBP_LINK = "https://www.demoplumbing.example/valves?utm_source=gbp&utm_medium=social&utm_campaign=job-posts"
TEXT = GBP_TEXT + "\nCall 555-010-0199"
CAPTIONS = {"facebook": TEXT, "instagram": TEXT + "\n\n#plumber #demoplumbing"}
LINK = "https://www.demoplumbing.example/valves?utm_source=facebook&utm_medium=social&utm_campaign=job-posts"


def _runner():
    spec = importlib.util.spec_from_file_location("run_scheduled_social", ROOT / "scripts" / "run-scheduled-social.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _req(payload=None, approval_id=None):
    return ToolRequest(businessKey="demo-client", approvalId=approval_id, dryRun=approval_id is None,
                       payload=payload or {})


def _execute(fn, payload):
    """A dry run, then the same call with its approvalId."""
    dry = fn(_req(payload), None)
    done = fn(_req(payload, dry.get("approvalId")), None)
    assert done.get("executed"), dry["ruleChecks"]


def test_one_job_goes_to_three_platforms_with_only_this_clients_text(
        fake_s3, demo_profile, monkeypatch, tmp_path):
    folder = tmp_path / "Ready"
    folder.mkdir()
    files = [str(folder / "PXL_20260425_002948011.jpg"), str(folder / "PXL_20260425_003100000.jpg")]
    for path, colour in zip(files, ("red", "blue")):
        Image.new("RGB", (1200, 900), colour).save(path)
    (folder / "PXL_20260425_004000000.mp4").write_bytes(b"demo video")
    demo_profile(readyFolder=str(folder))
    monkeypatch.setattr(approval_store, "_MEMORY_APPROVAL_STORE", approval_store.InMemoryApprovalStore())
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    social = load_service_module("social", "tools.jobs")
    gbp = load_service_module("gbp", "tools.photo_post")
    monkeypatch.setattr(gbp, "_now", lambda: NOW)
    meta = load_service_module("meta-ads", "tools.photo_post")
    monkeypatch.setattr(meta, "_now", lambda: NOW)
    monkeypatch.setattr(meta, "load_meta_ads_config", lambda **k: {"access_token": "tok", "page_id": "999"})
    monkeypatch.setattr(meta, "get_page_access_token", lambda *a, **k: "page-tok")
    monkeypatch.setattr(meta, "get_instagram_user_id", lambda *a, **k: "178")
    monkeypatch.setattr(meta, "check_instagram_publish_access", lambda *a, **k: (True, "ok", "demo"))
    monkeypatch.setattr(meta, "_graph_request", lambda *a, **k: {"name": "Demo Plumbing Page", "instagram_business_account": {"id": "178"}})

    def scan():
        return social.find_new_jobs(_req(), None)["data"]

    [job] = scan()["jobs"]
    assert job["missingPlatforms"] == ["gbp", "facebook", "instagram"] and len(scan()["videos"]) == 1
    _execute(gbp.schedule_photo_post, {"filePath": files[0], "jobFiles": files, "jobKey": job["jobKey"],
                                       "scheduledTime": SLOT, "summary": GBP_TEXT, "link": GBP_LINK})
    for platform in ("facebook", "instagram"):
        _execute(meta.schedule_photo_post, {"platform": platform, "jobKey": job["jobKey"], "files": files,
                                            "scheduledTime": SLOT, "caption": CAPTIONS[platform],
                                            **({"link": LINK} if platform == "facebook" else {})})
    after = scan()
    assert after["jobs"] == [] and after["videos"][0]["missingPlatforms"] == ["facebook", "instagram"]
    entries = media_queue.list_entries(states=("pending",), business_key="demo-client")
    assert sorted(e["platform"] for e in entries) == ["facebook", "gbp", "instagram"]
    assert len({e["scheduledAt"] for e in entries}) == 1  # one slot for the job
    blob = json.dumps(entries)
    assert not any(other in blob for other in ("mariachielcuis", "626-922-0091", "rnrelectrician", "818-430-4020"))

    published = []

    def record(entry):
        published.append(entry["platform"])
        return {}

    runner = _runner()
    counts = runner.run_once(now=DUE, publishers={p: record for p in ("gbp", "facebook", "instagram")})
    assert counts["published"] == 3 and counts["failed"] == 0
    assert sorted(published) == ["facebook", "gbp", "instagram"]
