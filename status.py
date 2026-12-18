from infra import payload, bucket
import boto3

v = payload()
s = boto3.client(
    "s3",
    region_name="ru-central1",
    endpoint_url="https://storage.yandexcloud.net",
    aws_access_key_id=v["api_id"],
    aws_secret_access_key=v["api_secret"],
)
print(
    s.get_object(Bucket=bucket, Key="releases/status")["Body"].read().decode()[-6400:]
)
