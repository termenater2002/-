"""Bounded load test with independent accounts and fixed-rate scheduling."""

import os, time, secrets, uuid, statistics, httpx, json, collections
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

client = httpx.Client(base_url=os.environ["TEST_URL"] + "/api/v1/", timeout=10)
users = []


def request(token, path, body=None):
    r = client.request(
        "POST" if body else "GET",
        path,
        headers={
            **({"Authorization": "Bearer " + token} if token else {}),
            "Idempotency-Key": str(uuid.uuid4()),
        },
        json=body,
    )
    if r.status_code >= 400:
        raise RuntimeError(str(r.status_code))
    return r.json()


def hit(i):
    token, cid = users[i % 10]
    path = [
        "cacti",
        "users/me",
        "species?query=Ech",
        "cacti/" + cid + "/history",
        "cacti/" + cid + "/recommendations",
        "notifications",
    ][(i // 10 + i) % 6]
    start = time.monotonic()
    try:
        request(token, path)
    except Exception as e:
        return (
            type(e).__name__ if not isinstance(e, RuntimeError) else str(e)
        ), time.monotonic() - start
    return "200", time.monotonic() - start


def run():
    for _ in range(10):
        token = request(
            "",
            "auth/register",
            dict(
                email=uuid.uuid4().hex + "@example.com",
                password=secrets.token_urlsafe(24),
            ),
        )["tokens"]["access_token"]
        profile = request(token, "cacti", dict(name="Контроль нагрузки"))
        users.append((token, profile["id"]))
    duration = int(os.environ.get("SECONDS_TEST", "120"))
    jobs = []
    with ThreadPoolExecutor(10) as pool:
        start = time.monotonic()
        for sec in range(duration):
            rate = 5 if sec % 60 < 5 else 2
            for tick in range(rate):
                time.sleep(max(0, start + sec + tick / rate - time.monotonic()))
                jobs.append(pool.submit(hit, len(jobs)))
            if sec % 30 == 0:
                print("elapsed", sec, flush=True)
    elapsed = time.monotonic() - start
    results = [j.result() for j in jobs]
    times = [t for code, t in results if code == "200"]
    q = statistics.quantiles(times, n=100, method="inclusive")
    report = dict(
        elapsed=elapsed,
        accounts=len(users),
        counts=collections.Counter(code for code, _ in results),
        p50=q[49],
        p95=q[94],
        p99=q[98],
        maximum=max(times),
    )
    Path("load-results.json").write_text(json.dumps(report, indent=2))
    print(report)


if __name__ == "__main__":
    try:
        run()
    finally:
        for token, cid in users:
            client.delete(
                "cacti/" + cid, headers={"Authorization": "Bearer " + token}
            ).raise_for_status()
            request(token, "auth/logout", {"logout": True})
