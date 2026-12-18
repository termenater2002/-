import collections
import os, secrets, uuid, time
from pathlib import Path
import httpx


def local_stack():
    import tempfile, pgserver, boto3, moto
    from fastapi.testclient import TestClient

    folder = tempfile.TemporaryDirectory()
    server = pgserver.get_server(Path(folder.name) / "pg", cleanup_mode="delete")
    os.environ.update(
        DATABASE_URL=server.get_uri(),
        JWT_KEY=secrets.token_hex(32),
        BUCKET="cactus-local",
        AWS_ACCESS_KEY_ID="test",
        AWS_SECRET_ACCESS_KEY="test",
    )
    mock = moto.mock_aws()
    mock.start()
    import common, worker, api

    common.s3 = api.s3 = worker.s3 = boto3.client("s3", region_name="us-east-1")
    common.s3.create_bucket(Bucket=common.bucket)
    common.init()
    common.queue = worker.queue = boto3.client("sqs", region_name="us-east-1")
    import json

    for kind in ("ml", "video"):
        dlq = common.queue.create_queue(QueueName=kind + "-tasks-dlq")["QueueUrl"]
        arn = common.queue.get_queue_attributes(
            QueueUrl=dlq, AttributeNames=["QueueArn"]
        )["Attributes"]["QueueArn"]
        common.queue.create_queue(
            QueueName=kind + "-tasks",
            Attributes={
                "RedrivePolicy": json.dumps(
                    {"maxReceiveCount": "3", "deadLetterTargetArn": arn}
                )
            },
        )
    client = TestClient(api.app)
    return client, folder, server, mock, common, worker, api


def test_flow():
    url = os.getenv("TEST_URL")
    if not url:
        import json

        client, folder, server, mock, common, worker, api = local_stack()
    else:
        client = httpx.Client(base_url=url, timeout=40)
    token = ""

    def call(method, path, body=None, status=200, key=None):
        r = client.request(
            method,
            "/api/v1/" + path,
            json=body,
            headers={
                "Idempotency-Key": key or str(uuid.uuid4()),
                **({"Authorization": "Bearer " + token} if token else {}),
            },
        )
        assert r.status_code == status, (
            path,
            r.status_code,
            r.text[:200] if r.status_code >= 400 else "",
        )
        if status == 202:
            assert r.headers.get("Location")
        return r.json()

    def wait(task, kind="ml"):
        if not url:
            with common.db() as c:
                msg = c.execute(
                    "select payload from task_outbox where task_id=%s", (task,)
                ).fetchone()["payload"]
            from unittest.mock import patch

            with patch.object(common.queue, "send_message", side_effect=TimeoutError()):
                try:
                    worker.publish()
                except TimeoutError:
                    pass
                else:
                    raise AssertionError()
            assert worker.process(kind, {**msg, "extra": True}, 1)
            assert worker.process("ml" if kind == "video" else "video", msg, 1)
            assert call("GET", "tasks/" + task)["status"] == "pending_publish"
            assert worker.publish()
            worker.consume(kind)
            assert call("GET", "tasks/" + task)["status"] == "completed"
            assert worker.process(kind, msg, 2)
        for _ in range(60):
            t = call("GET", "tasks/" + task)
            if t["status"] == "completed":
                return t["result"]
            assert t["status"] != "failed", t["error"]
            time.sleep(3)
        raise TimeoutError(task)

    def upload(cid=None, broken=False):
        data = (
            b"bad file"
            if broken
            else Path(os.getenv("TEST_IMAGE", "/tmp/cactus.jpg")).read_bytes()
        )
        x = call(
            "POST",
            "photos/upload-url",
            dict(
                file_size_bytes=len(data),
                content_type="image/jpeg",
                purpose="condition_analysis" if cid else "species_recognition",
                cactus_id=cid,
            ),
        )
        form = x["upload"]
        if url:
            r = httpx.post(
                form["url"],
                data=form["fields"],
                files={"file": ("plant.jpg", data, "image/jpeg")},
                headers={"Origin": url},
                timeout=45,
            )
            assert r.is_success, (r.status_code, r.text[:100])
            assert r.headers.get("access-control-allow-origin") == url
        else:
            common.put(form["fields"]["key"], data, "image/jpeg")
        path = "photos/" + x["photo_id"] + "/complete"
        if broken:
            assert (
                call("POST", path, status=422)["error"]["code"] == "INVALID_FILE_FORMAT"
            )
            return
        result = call("POST", path, status=200 if cid else 202)
        if not cid:
            assert (
                call("POST", path, status=202)["task"]["task_id"]
                == result["task"]["task_id"]
            )
            prediction = wait(result["task"]["task_id"])
            print("prediction", prediction["detected_species"], flush=True)
        return x["photo_id"]

    def account():
        return dict(
            email=uuid.uuid4().hex + "@example.com", password=secrets.token_urlsafe(20)
        )

    credentials = account()
    token = call("POST", "auth/register", credentials)["tokens"]["access_token"]
    call("GET", "users/me")
    call("POST", "auth/logout")
    call("GET", "users/me", status=401)
    pair = call("POST", "auth/login", credentials)["tokens"]
    token = call("POST", "auth/refresh", pair)["tokens"]["access_token"]
    call("POST", "auth/refresh", pair, status=401)
    if not url:
        import psycopg
        from unittest.mock import patch

        with patch.object(api, "db", side_effect=psycopg.OperationalError()):
            assert (
                call("GET", "users/me", status=503)["error"]["code"]
                == "SERVICE_UNAVAILABLE"
            )
        with patch.object(api, "db", side_effect=RuntimeError()):
            assert (
                call("GET", "users/me", status=500)["error"]["code"] == "INTERNAL_ERROR"
            )
        for payload, mime, status in (
            (b"{", "application/json", 400),
            (b"{}", "text/plain", 415),
            (b" " * 2500001, "application/json", 413),
        ):
            response = client.post(
                "/api/v1/cacti",
                content=payload,
                headers={"Content-Type": mime, "Authorization": "Bearer " + token},
            )
            assert response.status_code == status
            assert response.json()["request_id"]
        with patch.object(
            api,
            "rates",
            collections.defaultdict(
                lambda: collections.deque([time.monotonic()] * 900)
            ),
        ):
            response = client.get("/api/v1/users/me")
            assert (
                response.status_code == 429 and response.headers["Retry-After"] == "10"
            )
    print("auth ok", flush=True)
    bad = dict(
        purpose="species_recognition", file_size_bytes=100, content_type="image/jpeg"
    )
    call("POST", "photos/upload-url", {**bad, "content_type": "image/gif"}, 422)
    call("POST", "photos/upload-url", {**bad, "file_size_bytes": 10485761}, 422)
    empty = call("POST", "photos/upload-url", bad)["photo_id"]
    assert (
        call("POST", "photos/" + empty + "/complete", status=422)["error"]["code"]
        == "FILE_NOT_UPLOADED"
    )
    assert call("GET", "photos/" + empty + "/status")["upload_status"] == "invalid"
    call("DELETE", "photos/" + empty)
    upload(broken=True)
    first = upload()
    species = call("GET", "species?query=Echino")["items"][0]["species_id"]
    b = dict(name="Тест", photo_id=first, species_id=species)
    key = str(uuid.uuid4())
    cactus = call("POST", "cacti", b, key=key)
    assert call("POST", "cacti", b, key=key) == cactus
    call("POST", "cacti", {}, 409, key)
    cid = cactus["id"]
    path = "cacti/" + cid
    call("DELETE", path + "/history", status=404)
    call("DELETE", "photos/" + first + "/status", status=404)
    call("PATCH", path, dict(expected_version=1, name="Новый"))
    call("PATCH", path, dict(expected_version=1, name="Старый"), 409)
    assert call("GET", path + "/recommendations")["items"]
    for _ in range(2):
        call("POST", "notifications/refresh")
    notes = call("GET", "notifications")["items"]
    assert len(notes) == 1
    call("PATCH", "notifications/" + notes[0]["id"], dict(is_read=True))
    second = upload(cid)
    assert len(call("GET", path + "/history")["items"]) == 2
    task = call(
        "POST",
        "photos/" + second + "/analysis",
        {"compare_with_photo_ids": [first]},
        202,
    )
    result = wait(task["task_id"])
    assert result["changes"] and result["visual_observations"]
    assert result["recommendations"] and result["model_version"] == "u2netp-orb-2"
    assert 0 <= result["confidence"] <= 1
    print("analysis ok", flush=True)
    call("POST", path + "/timelapses", dict(photo_ids=[first]), 422)
    call("POST", path + "/timelapses", dict(photo_ids=[first] * 61), 422)
    call("POST", path + "/timelapses", dict(photo_ids=[first, first]), 422)
    other = call("POST", "cacti", dict(name="Другой"))
    assert call("GET", "cacti/" + other["id"] + "/recommendations")["items"] == []
    call(
        "POST",
        "cacti/" + other["id"] + "/timelapses",
        dict(photo_ids=[first, second]),
        422,
    )
    call("DELETE", "cacti/" + other["id"])
    route = path + "/timelapses"
    call("POST", route, dict(format="png", photo_ids=[first]), 400)
    for ids in ([], [first] * 6, [first, first]):
        call("POST", route, dict(format="gif", photo_ids=ids), 422)
    body = dict(format="gif", photo_ids=[first])
    key = str(uuid.uuid4())
    gif = call("POST", route, body, 202, key)
    assert gif == call("POST", route, body, 202, key)
    wait(gif["task_id"], "video")
    gif_path = "timelapses/" + gif["timelapse_id"]
    result = call("GET", gif_path)
    assert result["gif_url"] and not result["video_url"]
    assert (
        result["format"] == "gif" and call("GET", route)["items"][0]["format"] == "gif"
    )
    if url:
        assert httpx.get(result["gif_url"]).content.startswith(b"GIF")
    print("gif ok", flush=True)
    movie = call("POST", path + "/timelapses", dict(photo_ids=[second, first]), 202)
    wait(movie["task_id"], "video")
    video_path = "timelapses/" + movie["timelapse_id"]
    video = call("GET", video_path)
    assert video["video_url"]
    if url:
        assert b"ftyp" in httpx.get(video["video_url"]).content[:32]
        time.sleep(1)
        assert video["video_url"] != call("GET", video_path)["video_url"]
    if not url:
        from unittest.mock import patch

        failed = call("POST", "photos/" + second + "/analysis", {}, 202)["task_id"]
        assert worker.publish()
        original = common.queue.change_message_visibility

        def expire(**kwargs):
            kwargs["VisibilityTimeout"] = 0
            return original(**kwargs)

        with (
            patch.object(worker, "ml", side_effect=TimeoutError()),
            patch.object(common.queue, "change_message_visibility", side_effect=expire),
        ):
            for expected in ["retrying", "retrying", "failed"]:
                worker.consume("ml")
                assert call("GET", "tasks/" + failed)["status"] == expected
        common.queue.receive_message(QueueUrl=common.queue_url("ml"))
        dead = common.queue.receive_message(QueueUrl=common.queue_url("ml") + "-dlq")[
            "Messages"
        ]
        assert json.loads(dead[0]["Body"])["task_id"] == failed
        print("retry and DLQ ok")
        with common.db() as c:
            c.execute("update photos set created_at=now()-interval '25 hours'")
        worker.maintenance()
        assert len(call("GET", path + "/history")["items"]) == 2
        with common.db() as c:
            assert not c.execute(
                "select 1 from photos where cactus_id is null"
            ).fetchone()
        print("24-hour cleanup ok")
    owner = token
    token = call("POST", "auth/register", account())["tokens"]["access_token"]
    for target in [
        path,
        video_path,
        gif_path,
        "photos/" + first + "/access-url",
        "tasks/" + movie["task_id"],
    ]:
        call("GET", target, status=403)
    token = owner
    call("DELETE", gif_path)
    call("GET", gif_path, status=404)
    call("DELETE", path)
    call("GET", path, status=404)
    if not url:
        with patch.object(common.s3, "delete_object", side_effect=TimeoutError()):
            worker.maintenance()
        with common.db() as c:
            assert c.execute("select 1 from cleanup where due>now()").fetchone()
            c.execute("update cleanup set due=now()")
        worker.maintenance()
        worker.maintenance()
        assert not common.s3.list_objects_v2(Bucket=common.bucket).get("Contents")
        mock.stop()
    print("video, isolation and deletion ok")


if __name__ == "__main__":
    test_flow()
