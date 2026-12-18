from infra import yc, ensure, folder, bucket, payload
import json, boto3, time

gateway = ensure(
    "serverless api-gateway",
    "cactus",
    "--network-name",
    "cactus",
    "--spec",
    "gateway.yaml",
)
origin = "https://" + gateway["domain"]
print(origin, flush=True)
ensure("container registry", "cactus")
ensure("storage bucket", bucket, "--max-size", "10737418240")
values = payload()
grants = []
for role in ["api", "ml", "video"]:
    name = "cactus-" + role
    sa = ensure("iam service-account", name)["id"]
    subject = "serviceAccount:" + sa
    grants.extend(
        [
            "--grants",
            f"grantee-id={sa},grant-type=grant-type-account,permission=permission-{p}",
        ]
        for p in ["read", "write"]
    )
    yc(
        "resource-manager folder add-access-binding",
        folder,
        "--role",
        "ymq.writer" if role == "api" else "ymq.reader",
        "--subject",
        subject,
    )
    if role + "_id" not in values:
        key = yc("iam access-key create", "--service-account-id", sa)
        values[role + "_id"] = key["access_key"]["key_id"]
        values[role + "_secret"] = key["secret"]
        yc(
            "lockbox secret add-version",
            "--name",
            "cactus",
            "--payload",
            "-",
            data=json.dumps([dict(key=k, text_value=v) for k, v in values.items()]),
        )
yc("storage bucket update", bucket, *sum(grants, []))
time.sleep(8)
q = boto3.client(
    "sqs",
    region_name="ru-central1",
    endpoint_url="https://message-queue.api.cloud.yandex.net",
    aws_access_key_id=values["api_id"],
    aws_secret_access_key=values["api_secret"],
)
reader = boto3.client(
    "sqs",
    region_name="ru-central1",
    endpoint_url="https://message-queue.api.cloud.yandex.net",
    aws_access_key_id=values["ml_id"],
    aws_secret_access_key=values["ml_secret"],
)
for kind, timeout in [("ml", 300), ("video", 1800)]:
    dlq = q.create_queue(QueueName=kind + "-tasks-dlq")["QueueUrl"]
    arn = reader.get_queue_attributes(QueueUrl=dlq, AttributeNames=["QueueArn"])[
        "Attributes"
    ]["QueueArn"]
    q.create_queue(
        QueueName=kind + "-tasks",
        Attributes={
            "VisibilityTimeout": str(timeout),
            "RedrivePolicy": json.dumps(
                {"deadLetterTargetArn": arn, "maxReceiveCount": "3"}
            ),
        },
    )

import urllib.request
import subprocess

token = subprocess.check_output(["yc", "iam", "create-token"]).decode().strip()
url = "https://storage.api.cloud.yandex.net/storage/v1/buckets/" + bucket
data = {
    "updateMask": "cors",
    "cors": [
        {
            "allowedMethods": ["METHOD_GET", "METHOD_HEAD", "METHOD_POST"],
            "allowedOrigins": [origin],
            "allowedHeaders": ["*"],
        }
    ],
}
urllib.request.urlopen(
    urllib.request.Request(
        url,
        method="PATCH",
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
        },
        data=json.dumps(data).encode(),
    )
).close()
