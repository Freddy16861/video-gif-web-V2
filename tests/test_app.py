import io
import os
import re
import time

import pytest
from PIL import Image

from conftest import gif_bytes, make_frame, png_bytes
from gifweb.config import find_ffmpeg
from gifweb.maintenance import run_cleanup
from gifweb.store import JobStore, new_state, new_task

try:
    find_ffmpeg()
    HAS_FFMPEG = True
except RuntimeError:
    HAS_FFMPEG = False

needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not available")


def upload(client, name, data, **fields):
    form = {"video": (io.BytesIO(data), name), **fields}
    return client.post("/", data=form, content_type="multipart/form-data")


def job_id_from(response):
    match = re.search(r"/status/([0-9a-f]{32})", response.headers["Location"])
    assert match, response.headers
    return match.group(1)


# ---------------------------------------------------------------- basics
def test_pages_render(client):
    assert client.get("/").status_code == 200
    assert b"birefnet-general-lite" in client.get("/").data
    assert client.get("/healthz").data == b"video-gif-web ok"


def test_unknown_job_ids_are_handled(client):
    assert client.get("/status/" + "0" * 32 + "/data").status_code == 404
    assert client.get("/frames/" + "0" * 32).status_code == 404
    assert client.get("/status/not-a-job").status_code == 404
    assert client.get("/review/" + "0" * 32).status_code == 302


def test_upload_rejects_bad_input(client):
    assert upload(client, "x.exe", b"MZ").status_code == 400
    assert client.post("/", data={}).status_code == 400
    assert upload(client, "a.png", png_bytes(make_frame((1, 2, 3))), fps="nope").status_code == 400


def test_upload_size_limit(client, app):
    app.config["MAX_CONTENT_LENGTH"] = 1024
    response = upload(client, "a.png", b"0" * 5000)
    assert response.status_code == 413


def test_preview_image(client):
    response = client.post("/preview", data={"video": (io.BytesIO(png_bytes(make_frame((9, 9, 9), (200, 120)))), "a.png"),
                                             "width": "100"}, content_type="multipart/form-data")
    body = response.get_json()
    assert response.status_code == 200 and body["width"] == 100 and body["image"].startswith("data:image/png")
    assert body["components"]


def test_presets_api(client):
    assert client.post("/api/presets", json={"name": "fast", "values": {"fps": 8, "x": 1}}).status_code == 200
    assert client.get("/api/presets").get_json()["fast"] == {"fps": 8}
    assert client.post("/api/presets", json={"name": "", "values": {}}).status_code == 400
    assert client.delete("/api/presets?name=fast").status_code == 200
    assert client.delete("/api/presets?name=fast").status_code == 404


# ---------------------------------------------------------------- full flows
def test_image_legacy_flow_produces_download(client, services):
    response = upload(client, "pic.png", png_bytes(make_frame((200, 50, 50))), legacy_flow="on")
    job_id = job_id_from(response)
    task = client.get(f"/status/{job_id}/data").get_json()
    assert task["status"] == "completed", task
    download = client.get(task["download_url"])
    assert download.status_code == 200 and Image.open(io.BytesIO(download.data)).size == (64, 48)
    # the workspace is cleaned after a legacy run
    assert not (services.settings.upload_dir / job_id).exists()


def test_download_blocks_path_traversal(client, services):
    job_id = job_id_from(upload(client, "pic.png", png_bytes(make_frame((1, 2, 3))), legacy_flow="on"))
    secret = services.settings.output_dir / "secret.txt"
    secret.write_text("top secret")
    for name in ("../secret.txt", "..\\secret.txt", "%2e%2e/secret.txt", "../../data/secret.key"):
        response = client.get(f"/download/{job_id}", query_string={"filename": name})
        assert response.status_code == 404, name
        assert b"top secret" not in response.data


@needs_ffmpeg
def test_video_review_and_finalize_flow(client, services):
    job_id = job_id_from(upload(client, "clip.gif", gif_bytes(4), fps="10", output_mode="gif"))
    assert client.get(f"/status/{job_id}/data").get_json()["status"] == "review"
    review = client.get(f"/review/{job_id}")
    assert review.status_code == 200 and b'id="frames-grid"' in review.data and b'id="finalize-btn"' in review.data
    status = client.get(f"/status/{job_id}")
    assert status.status_code == 200 and b'id="bar"' in status.data
    listing = client.get(f"/frames/{job_id}").get_json()
    assert listing["frame_count"] == 4
    first = listing["frames"][0]
    assert client.get(first["image_url"]).status_code == 200
    assert client.get(first["thumbnail_url"]).status_code == 200
    assert client.get(f"/frames/{job_id}/media/..%2F..%2Fx.png").status_code == 404

    assert client.delete(f"/frames/{job_id}/3").get_json()["frame"]["deleted"]
    assert client.post(f"/frames/{job_id}/2/confirm", json={"confirmed": True}).get_json()["frame"]["confirmed"]
    assert client.delete(f"/frames/{job_id}/99").status_code == 404

    # a reprocess without background removal still rebuilds from the source frame
    reprocessed = client.post(f"/frames/{job_id}/1/reprocess", json={"remove_bg": False, "threshold": "10"})
    assert reprocessed.status_code == 200, reprocessed.data
    assert client.post(f"/frames/{job_id}/1/reprocess", json={"feather": "abc"}).status_code == 400

    # manual erase brush
    mask = client.post(f"/frames/{job_id}/0/mask", json={"strokes": [{"points": [[5, 5]], "radius": 4}], "width": 64, "height": 48})
    assert mask.status_code == 200

    assert client.post(f"/frames/{job_id}/smooth", json={"strength": 0.5}).get_json()["ok"]

    for mode, ext in (("gif", ".gif"), ("webp", ".webp"), ("apng", ".png")):
        done = client.post(f"/frames/{job_id}/finalize", json={"output_mode": mode, "fps": 10, "filename": "my clip?"})
        body = done.get_json()
        assert done.status_code == 200 and body["frame_count"] == 3 and body["filename"].endswith(ext), body
        file = client.get(body["download_url"])
        assert file.status_code == 200
        with Image.open(io.BytesIO(file.data)) as img:
            assert img.n_frames == 3
    assert client.get(f"/status/{job_id}/data").get_json()["status"] == "completed"


@needs_ffmpeg
def test_frame_limit_is_enforced(client, services):
    services.settings.max_frames = 2
    job_id = job_id_from(upload(client, "clip.gif", gif_bytes(6), fps="10"))
    assert client.get(f"/frames/{job_id}").get_json()["frame_count"] == 2


def test_failed_job_reports_error(client):
    job_id = job_id_from(upload(client, "broken.mp4", b"not a video", fps="10"))
    task = client.get(f"/status/{job_id}/data").get_json()
    assert task["status"] == "failed" and "无法读取" in task["error"] and "D:" not in task["error"]


# ---------------------------------------------------------------- persistence / maintenance
def test_store_persists_and_marks_interrupted_jobs(tmp_path):
    store = JobStore(tmp_path)
    done, active = "a" * 32, "b" * 32
    store.create(done, {**new_task(), "status": "review"}, {**new_state(done), "frames_ready": True})
    store.create(active, {**new_task(), "status": "running"}, new_state(active))
    reloaded = JobStore(tmp_path)
    assert reloaded.load() == 2
    assert reloaded.task(done)["status"] == "review" and reloaded.state(done)["frames_ready"]
    assert reloaded.task(active)["status"] == "failed"


def test_cleanup_removes_expired_jobs_and_orphans(services):
    settings, store = services.settings, services.store
    old, fresh, active = "1" * 32, "2" * 32, "3" * 32
    for job_id, status in ((old, "completed"), (fresh, "completed"), (active, "running")):
        store.create(job_id, {**new_task(), "status": status}, new_state(job_id))
        (settings.upload_dir / job_id).mkdir()
        (settings.output_dir / job_id).mkdir()
    long_ago = time.time() - 72 * 3600
    for job_id in (old, active):
        os.utime(store._path(job_id), (long_ago, long_ago))
    orphan = settings.upload_dir / ("9" * 32)
    orphan.mkdir()
    os.utime(orphan, (long_ago, long_ago))

    result = run_cleanup(store, settings)
    assert result == {"expired": 1, "orphans": 1}
    assert not store.exists(old) and not (settings.upload_dir / old).exists()
    assert store.exists(fresh) and (settings.upload_dir / fresh).exists()
    assert store.exists(active)  # running jobs are never reaped
    assert not orphan.exists()


# ---------------------------------------------------------------- recent jobs API
def test_jobs_api_lists_and_deletes(client, services):
    first = job_id_from(upload(client, "first.png", png_bytes(make_frame((9, 9, 9))), legacy_flow="on"))
    second = job_id_from(upload(client, "second.png", png_bytes(make_frame((9, 9, 9))), legacy_flow="on"))
    jobs = client.get("/api/jobs").get_json()
    assert [j["id"] for j in jobs] == [second, first]
    assert jobs[0]["source_name"] == "second.png" and jobs[0]["status"] == "completed" and jobs[0]["download_url"]
    assert jobs[0]["review_url"] is None  # legacy flow has no frames to review

    assert client.delete(f"/api/jobs/{first}").get_json() == {"ok": True}
    assert client.delete(f"/api/jobs/{first}").status_code == 404
    assert not (services.settings.output_dir / first).exists()
    assert client.post("/api/jobs/clear-finished").get_json()["removed"] == 1
    assert client.get("/api/jobs").get_json() == []


def test_jobs_api_refuses_to_delete_active_jobs(client, services):
    job_id = "c" * 32
    services.store.create(job_id, {**new_task(), "status": "running"}, new_state(job_id))
    assert client.delete(f"/api/jobs/{job_id}").status_code == 409
    assert client.post("/api/jobs/clear-finished").get_json()["removed"] == 0
    assert services.store.exists(job_id)


@needs_ffmpeg
def test_review_job_is_listed_with_review_link(client):
    job_id = job_id_from(upload(client, "clip.gif", gif_bytes(3), fps="10"))
    job = client.get("/api/jobs").get_json()[0]
    assert job["id"] == job_id and job["status"] == "review" and job["review_url"] == f"/review/{job_id}"
    assert job["frame_count"] == 3 and job["file_type"] == "video"
