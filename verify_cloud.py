import boto3, urllib.request, urllib.parse, json, subprocess
from infra import folder, payload, bucket

v = payload()
q = boto3.client(
    "sqs",
    region_name="ru-central1",
    endpoint_url="https://message-queue.api.cloud.yandex.net",
    aws_access_key_id=v["ml_id"],
    aws_secret_access_key=v["ml_secret"],
)
for kind in ["ml", "video"]:
    for suffix in ["", "-dlq"]:
        name = kind + "-tasks" + suffix
        url = q.get_queue_url(QueueName=name)["QueueUrl"]
        a = q.get_queue_attributes(QueueUrl=url, AttributeNames=["All"])["Attributes"]
        print(
            name,
            a.get("VisibilityTimeout"),
            a.get("RedrivePolicy"),
            a.get("ApproximateNumberOfMessages"),
        )
s = boto3.client(
    "s3",
    region_name="ru-central1",
    endpoint_url="https://storage.yandexcloud.net",
    aws_access_key_id=v["api_id"],
    aws_secret_access_key=v["api_secret"],
)
print(
    "Media count",
    sum(
        s.list_objects_v2(Bucket=bucket, Prefix=p)["KeyCount"]
        for p in ["users/", "timelapses/"]
    ),
)
token = subprocess.check_output(["yc", "iam", "create-token"]).decode().strip()
url = (
    "https://monitoring.api.cloud.yandex.net/monitoring/v2/metrics?"
    + urllib.parse.urlencode(dict(folderId=folder, selectors='{service="cactus"}'))
)
try:
    r = json.load(
        urllib.request.urlopen(
            urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
        )
    )
    print("Metrics", [x.get("name") for x in r.get("metrics", [])])
except urllib.error.HTTPError as e:
    print(e.code, e.read()[:180])
