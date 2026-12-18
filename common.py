import os, json, io, logging
from datetime import datetime, timezone
from pathlib import Path
import boto3, psycopg
from botocore.config import Config
from psycopg.rows import dict_row
from PIL import Image, ImageOps

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("cactus")
env = os.environ
bucket = env["BUCKET"]
s3 = boto3.client(
    "s3",
    endpoint_url=env.get("S3_ENDPOINT", "https://storage.yandexcloud.net"),
    region_name="ru-central1",
    config=Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        retries={"max_attempts": 2},
    ),
)
queue = boto3.client(
    "sqs",
    endpoint_url=env.get("SQS_ENDPOINT", "https://message-queue.api.cloud.yandex.net"),
    region_name="ru-central1",
)


def db():
    return psycopg.connect(
        env.get("DATABASE_URL", ""),
        row_factory=dict_row,
        connect_timeout=5,
        prepare_threshold=None,
    )


def now():
    return datetime.now(timezone.utc)


def decode(data):
    with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as im:
        if im.width * im.height > 24000000:
            raise ValueError()
        mime = im.get_format_mimetype()
        im.load()
        return ImageOps.exif_transpose(im).convert("RGB"), mime


def read(key):
    return s3.get_object(Bucket=bucket, Key=key)["Body"].read()


def put(key, data, mime):
    s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType=mime)


def queue_url(kind):
    return queue.get_queue_url(QueueName=kind + "-tasks")["QueueUrl"]


def init():
    with db() as c:
        c.execute(Path("schema.sql").read_text())
        for name, (description, care) in json.loads(
            Path("species.json").read_text()
        ).items():
            sid = c.execute(
                "insert into species(name) values(%s) on conflict(name) do update set name=excluded.name returning id",
                (name,),
            ).fetchone()["id"]
            for season, title, advice in [
                (
                    "winter",
                    "Зима",
                    "В прохладе грунт сохнет медленнее. Проверяйте его перед поливом.",
                ),
                (
                    "spring",
                    "Весна",
                    "Приучайте растение к весеннему солнцу постепенно.",
                ),
                (
                    "summer",
                    "Лето",
                    "В жару обеспечьте приток воздуха и следите за перегревом горшка.",
                ),
                (
                    "autumn",
                    "Осень",
                    "По мере сокращения светового дня проверяйте, как быстро просыхает грунт.",
                ),
            ]:
                c.execute(
                    "insert into recommendation_templates(species_id,season,category,title,body) values(%s,%s,'care',%s,%s) on conflict(species_id,season,category) do update set body=excluded.body",
                    (sid, season, title + " · " + name, care + " " + advice),
                )


if __name__ == "__main__":
    init()
