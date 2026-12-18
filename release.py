import json
from infra import folder
from infra import payload, bucket, yc, state
import hashlib, tarfile, boto3

v = payload()
s = boto3.client(
    "s3",
    region_name="ru-central1",
    endpoint_url="https://storage.yandexcloud.net",
    aws_access_key_id=v["api_id"],
    aws_secret_access_key=v["api_secret"],
)
open("telemetry.json", "w").write(
    json.dumps(
        dict(lock=yc("lockbox secret get", "--name", "cactus")["id"], folder=folder)
    )
)
archive = state / "app.tar.gz"
with tarfile.open(archive, "w:gz") as tar:
    for name in "api.py common.py worker.py vision.py schema.sql requirements.txt compose.yaml Dockerfile index.html species.json .dockerignore segment.py features.py model/dino.onnx model/head.npz model/u2netp.onnx faults.py faults.sh prepare.sh observe.py agent.py restore-check.sh monitor.py telemetry.json".split():
        tar.add(name)
version = hashlib.sha256(archive.read_bytes()).hexdigest()
s.upload_file(str(archive), bucket, "releases/" + version)
yc("compute instance add-metadata", "cactus", "--metadata", "release=" + version)
print(version[:12])
