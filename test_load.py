import time, os, secrets, uuid, httpx, statistics, json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor


def test_load():
    origin = os.environ["TEST_URL"]
    client = httpx.Client(base_url=origin + "/api/v1/", timeout=40)
    credentials = dict(
        email=uuid.uuid4().hex + "@example.com", password=secrets.token_urlsafe(16)
    )

    def request(method, path, token="", data=None):
        r = client.request(
            method,
            path,
            headers={
                "Idempotency-Key": str(uuid.uuid4()),
                **({"Authorization": "Bearer " + token} if token else {}),
            },
            json=data,
        )
        if not r.is_success:
            raise RuntimeError(path, r.status_code)
        return r.json()

    state = Path(".deploy/expiry-test")
    state.parent.mkdir(mode=0o700, exist_ok=True)
    if state.exists() and not os.getenv("CHECK_EXPIRY"):
        raise RuntimeError("Finish CHECK_EXPIRY before another test")
    if os.getenv("CHECK_EXPIRY") and state.exists():
        saved = json.loads(state.read_text())
        assert saved["origin"] == origin
        token = saved["token"]
        if time.time() < saved["start"] + 910:
            print("remaining", int(saved["start"] + 910 - time.time()))
            return
        try:
            for route, record, field in saved["links"]:
                old = client.get(record)
                fresh = request("GET", route, token)
                new = client.get(fresh[field])
                print(field, old.status_code, new.status_code, flush=True)
                assert old.status_code == 403 and new.is_success
        finally:
            request("DELETE", saved["path"], token)
            state.unlink()
        return
    tokens = [
        request("POST", "auth/register" if i == 0 else "auth/login", data=credentials)[
            "tokens"
        ]["access_token"]
        for i in range(10)
    ]

    def timed(i):
        time.sleep(i % 5 / 5)
        start = time.monotonic()
        request("GET", "cacti", tokens[i % 10])
        return time.monotonic() - start

    with ThreadPoolExecutor(5) as pool:
        times = []
        for i in range(0, 30, 5):
            times.extend(pool.map(timed, range(i, i + 5)))
        print(
            "30 GET, 10 sessions p95",
            round(statistics.quantiles(times, n=20, method="inclusive")[-1], 3),
            flush=True,
        )
    token = tokens[0]
    count = int(os.getenv("FRAMES", "30"))
    assert 2 <= count <= 60
    profile = request("POST", "cacti", token, dict(name=f"Проверка {count} кадров"))[
        "id"
    ]
    path = "cacti/" + profile
    data = Path(os.getenv("TEST_IMAGE", "/tmp/cactus.jpg")).read_bytes()

    def frame(i):
        x = request(
            "POST",
            "photos/upload-url",
            token,
            dict(
                cactus_id=profile,
                file_size_bytes=len(data),
                content_type="image/jpeg",
                purpose="condition_analysis",
            ),
        )
        form = x["upload"]
        r = client.post(
            form["url"],
            data=form["fields"],
            files={"file": ("cactus.jpg", data, "image/jpeg")},
        )
        assert r.is_success, r.status_code
        request("POST", "photos/" + x["photo_id"] + "/complete", token)
        return x["photo_id"]

    try:
        with ThreadPoolExecutor(3) as pool:
            ids = list(pool.map(frame, range(count)))
        start = time.monotonic()
        task = request("POST", path + "/timelapses", token, dict(photo_ids=ids))
        print("create", round(time.monotonic() - start, 3), flush=True)
        for _ in range(80):
            t = request("GET", "tasks/" + task["task_id"], token)
            if t["status"] == "completed":
                break
            assert t["status"] != "failed", t["error"]
            time.sleep(3)
        assert t["status"] == "completed"
        video = request("GET", "timelapses/" + task["timelapse_id"], token)
        print(count, "frames", round(time.monotonic() - start, 2), flush=True)
        import subprocess

        info = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_name,r_frame_rate,width,height,duration",
                "-of",
                "csv",
                "pipe:0",
            ],
            input=client.get(video["video_url"]).content,
        )
        print(info.decode(), flush=True)
        if os.getenv("CHECK_EXPIRY"):
            photo_path = "photos/" + ids[0] + "/access-url"
            video_path = "timelapses/" + task["timelapse_id"]
            photo = request("GET", photo_path, token)
            assert client.get(photo["url"]).is_success
            with state.open("x") as f:
                os.fchmod(f.fileno(), 0o600)
                json.dump(
                    dict(
                        origin=origin,
                        path=path,
                        token=token,
                        start=time.time(),
                        links=[
                            (photo_path, photo["url"], "url"),
                            (video_path, video["video_url"], "video_url"),
                        ],
                    ),
                    f,
                )
            print("saved expiry test")
    finally:
        if not state.exists():
            request("DELETE", path, token)


if __name__ == "__main__":
    test_load()
