import time, subprocess, re
from pathlib import Path
import boto3


def env(name):
    return dict(x.split("=", 1) for x in Path(name + ".env").read_text().splitlines())


values = env("api")
s = boto3.client(
    "s3",
    region_name="ru-central1",
    endpoint_url="https://storage.yandexcloud.net",
    aws_access_key_id=values["AWS_ACCESS_KEY_ID"],
    aws_secret_access_key=values["AWS_SECRET_ACCESS_KEY"],
)


def command(*args):
    return subprocess.run(args, capture_output=True, text=True).stdout


def redact(data):
    for name in ["api", "ml", "video"]:
        for k, v in env(name).items():
            if k in [
                "AWS_SECRET_ACCESS_KEY",
                "AWS_ACCESS_KEY_ID",
                "PGPASSWORD",
                "JWT_KEY",
            ]:
                data = data.replace(v, "***")
    return re.sub(r"https?://\S+", "[url]", data)


for _ in range(60):
    status = command(
        "journalctl", "-u", "cactus", "--no-pager", "-n", "16", "-o", "cat"
    )
    status += command(
        "journalctl", "-u", "cactus-monitor", "--no-pager", "-n", "6", "-o", "cat"
    )
    status += command(
        "journalctl", "-u", "cactus-restore", "--no-pager", "-n", "4", "-o", "cat"
    )
    status += command(
        "journalctl", "-u", "cactus-faults", "--no-pager", "-n", "24", "-o", "cat"
    )
    containers = command("docker", "compose", "logs", "--tail", "5", "--no-color")
    s.put_object(
        Bucket=values["BUCKET"],
        Key="releases/status",
        Body=redact(status + containers).encode(),
    )
    time.sleep(12)
