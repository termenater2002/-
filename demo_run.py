"""Cloud acceptance run. Only public IDs, status codes and checksums reach the log."""

import csv, hashlib, io, json, os, secrets, subprocess, time, uuid
from datetime import datetime, timezone
from pathlib import Path
import httpx
from PIL import Image, ImageOps, ImageChops, ImageStat

origin = os.getenv("TEST_URL", "").rstrip("/")
root = Path(__file__).resolve().parent / "demo"
out = Path(os.getenv("DEMO_OUTPUT", "demo/run"))
out.mkdir(parents=True, exist_ok=True)
events = []
if origin:
    client = httpx.Client(base_url=origin + "/api/v1/", timeout=45)
else:
    from test_flow import local_stack
    import logging

    logging.disable(logging.INFO)
    client, folder, server, mock, common, worker, api = local_stack()
token = ""


def log(*args):
    line = (
        datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        + "  "
        + " ".join(map(str, args))
    )
    print(line, flush=True)
    events.append(line)
    (out / "run.log").write_text("\n".join(events) + "\n", encoding="utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def request(method, path, body=None, status=200, key=None):
    headers = {"Idempotency-Key": key or str(uuid.uuid4())}
    if token:
        headers["Authorization"] = "Bearer " + token
    response = client.request(
        method, path if origin else "/api/v1/" + path, headers=headers, json=body
    )
    log(
        method,
        path,
        response.status_code,
        "request_id=" + response.headers.get("x-request-id", "-"),
    )
    if response.status_code != status:
        raise RuntimeError(f"{path} expected {status}, got {response.status_code}")
    return response.json()


def verify(fmt, data, photos):
    if fmt == "gif":
        with Image.open(io.BytesIO(data)) as gif:
            assert gif.format == "GIF" and gif.n_frames == 5 and gif.info["loop"] == 0
            assert gif.size == (720, 540)
            for i, photo in enumerate(photos):
                gif.seek(i)
                assert gif.info["duration"] == 1000
                expected = ImageOps.pad(
                    ImageOps.exif_transpose(Image.open(io.BytesIO(photo))).convert(
                        "RGB"
                    ),
                    gif.size,
                    color="#171b18",
                )
                error = ImageStat.Stat(
                    ImageChops.difference(gif.convert("RGB"), expected)
                ).mean
                assert max(error) < 10, (i, error)
            log("GIF", gif.size, "5 frames x 1000 ms, loop=0, frame order verified")
    else:
        stream = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=codec_name,width,height,r_frame_rate,duration,nb_frames",
                    "-of",
                    "json",
                    "pipe:0",
                ],
                input=data,
            )
        )["streams"][0]
        assert stream["codec_name"] == "h264" and stream["r_frame_rate"] == "15/1"
        assert int(stream["nb_frames"]) == 75 and float(stream["duration"]) == 5
        assert (stream["width"], stream["height"]) == (1280, 720)
        log("MP4", json.dumps(stream))


def run():
    global token
    log("API", origin or "LOCAL TestClient / PostgreSQL / Moto S3 + SQS")
    with (root / "sources.csv").open() as f:
        rows = list(csv.DictReader(f))
    photos = [(root / "input" / r["file"]).read_bytes() for r in rows]
    assert len(photos) == len(set(map(sha, photos))) == 5
    assert [sha(d) for d in photos] == [r["sha256"] for r in rows]
    account = dict(
        email=uuid.uuid4().hex + "@example.com", password=secrets.token_urlsafe(20)
    )
    token = request("POST", "auth/register", account)["tokens"]["access_token"]
    profile = (
        "cacti/" + request("POST", "cacti", dict(name="Cactus Roulette · 5 фото"))["id"]
    )
    try:
        ids = []
        for row, data in zip(rows, photos):
            upload = request(
                "POST",
                "photos/upload-url",
                dict(
                    cactus_id=profile.split("/")[1],
                    purpose="condition_analysis",
                    content_type="image/jpeg",
                    file_size_bytes=len(data),
                ),
            )
            form = upload["upload"]
            pid = upload["photo_id"]
            if not origin:
                common.put(form["fields"]["key"], data, "image/jpeg")
                log(
                    "Moto S3 PUT", row["file"], "photo_id=" + pid, "sha256=" + sha(data)
                )
            else:
                assert (
                    form["method"] == "POST"
                    and httpx.URL(form["url"]).host == "storage.yandexcloud.net"
                )
                response = httpx.post(
                    form["url"],
                    data=form["fields"],
                    files={"file": (row["file"], data, "image/jpeg")},
                    headers={"Origin": origin},
                    timeout=45,
                )
                log(
                    "S3 POST",
                    row["file"],
                    response.status_code,
                    "photo_id=" + pid,
                    "sha256=" + sha(data),
                )
                assert (
                    response.is_success
                    and response.headers["access-control-allow-origin"] == origin
                )
            assert (
                request("POST", "photos/" + pid + "/complete")["upload_status"]
                == "uploaded"
            )
            ids.append(pid)
        assert len(set(ids)) == 5
        route = profile + "/timelapses"
        bad = request("POST", route, dict(format="gif", photo_ids=ids + [ids[0]]), 422)
        log("6 IDs rejected", bad["error"]["code"])
        for fmt in ["gif", "mp4"]:
            body = dict(format=fmt, photo_ids=ids[::-1])
            key = str(uuid.uuid4())
            job = request("POST", route, body, 202, key)
            log(
                fmt,
                "task_id=" + job["task_id"],
                "timelapse_id=" + job["timelapse_id"],
                job["status"],
                "photo_ids=" + json.dumps(body["photo_ids"]),
            )
            assert job == request("POST", route, body, 202, key)
            if not origin:
                assert worker.publish()
                worker.consume("video")
            for _ in range(80):
                task = request("GET", "tasks/" + job["task_id"])
                log("state", task["status"], "attempts", task["attempts"])
                if task["status"] == "completed":
                    break
                assert task["status"] != "failed"
                time.sleep(3)
            assert task["status"] == "completed"
            result = request("GET", "timelapses/" + job["timelapse_id"])
            assert result["format"] == fmt and result["photo_count"] == 5
            if not origin:
                with common.db() as c:
                    storage = c.execute(
                        "select storage_key from timelapses where id=%s",
                        (job["timelapse_id"],),
                    ).fetchone()["storage_key"]
                data = common.read(storage)
            else:
                response = httpx.get(
                    result["gif_url" if fmt == "gif" else "video_url"], timeout=45
                )
                assert response.status_code == 200 and response.headers[
                    "content-type"
                ] == ("image/gif" if fmt == "gif" else "video/mp4")
                data = response.content
            verify(fmt, data, photos)
            (out / ("cactus." + fmt)).write_bytes(data)
            log(
                "S3 GET" if origin else "Moto S3 GET",
                response.status_code if origin else "ok",
                fmt,
                len(data),
                "bytes sha256=" + sha(data),
            )
    finally:
        request("DELETE", profile)
        request("POST", "auth/logout")
    log("PASS")


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        log("FAILED", type(error).__name__)
        raise SystemExit(1)
    finally:
        client.close()
        if not origin:
            mock.stop()
