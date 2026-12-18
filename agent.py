import subprocess, urllib.request, json, time


def get(url, headers):
    return json.load(
        urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10)
    )


def report(start):
    token = get(
        "http://169.254.169.254/computeMetadata/v1/instance/service-accounts/default/token",
        {"Metadata-Flavor": "Google"},
    )["access_token"]
    conf = json.load(open("telemetry.json"))
    data = get(
        "https://payload.lockbox.api.cloud.yandex.net/lockbox/v1/secrets/"
        + conf["lock"]
        + "/payload",
        {"Authorization": "Bearer " + token},
    )
    api = next(x["textValue"] for x in data["entries"] if x["key"] == "MONIUM")
    out = subprocess.check_output(
        ["docker", "compose", "logs", "--no-color", "--since", str(start)], text=True
    )
    lines = [
        x
        for x in out.splitlines()
        if any(k in x for k in ["request_id=", "task_id=", "worker=", "cleanup retry"])
    ]
    subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "publisher",
            "python",
            "monitor.py",
        ],
        input=json.dumps([api, conf["folder"], lines[-1000:]]),
        text=True,
        check=True,
    )


start = int(time.time()) - 60
while True:
    end = int(time.time())
    try:
        report(start)
        start = end
    except Exception as e:
        print("monium error", type(e).__name__, flush=True)
    time.sleep(60)
