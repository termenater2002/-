import io, sys, time, tempfile, subprocess, threading
from pathlib import Path
from psycopg.types.json import Jsonb
from botocore.exceptions import ClientError
from common import (
    db,
    log,
    read,
    put,
    decode,
    s3,
    bucket,
    queue,
    queue_url,
    Image,
    ImageOps,
    json,
)


def publish():
    with db() as c:
        row = c.execute(
            "select * from task_outbox where published_at is null order by task_id limit 1 for update skip locked"
        ).fetchone()
        if not row:
            return False
        msg = row["payload"]
        url = queue_url("video" if msg["task_type"] == "timelapse_creation" else "ml")
        queue.send_message(QueueUrl=url, MessageBody=json.dumps(msg))
        c.execute(
            "update tasks set status='queued' where id=%s and status='pending_publish'",
            (row["task_id"],),
        )
        c.execute(
            "update task_outbox set published_at=now() where task_id=%s",
            (row["task_id"],),
        )
        return True


def maintenance():
    with db() as c:
        c.execute(
            "delete from photos where (cactus_id is null or upload_status!='uploaded') and created_at<now()-interval '24 hours'"
        )
        c.execute(
            "delete from idempotency_records where created_at<now()-interval '24 hours'"
        )
        c.execute("delete from user_sessions where expires_at<now() or revoked")
        for item in c.execute(
            "select key from cleanup where due<=now() order by due limit 25 for update skip locked"
        ).fetchall():
            try:
                s3.delete_object(Bucket=bucket, Key=item["key"])
            except Exception:
                c.execute(
                    "update cleanup set due=now()+interval '1 minute' where key=%s",
                    (item["key"],),
                )
                log.warning("cleanup retry")
            else:
                c.execute("delete from cleanup where key=%s", (item["key"],))
                if item["key"].endswith(".incoming"):
                    c.execute(
                        """insert into cleanup(key,due)
                        select %s,created_at+interval '16 minutes' from photos
                        where storage_key=%s and created_at>now()-interval '16 minutes'
                        on conflict do nothing""",
                        (item["key"], item["key"].removesuffix(".incoming")),
                    )


class Permanent(Exception):
    pass


def picture(key):
    try:
        return decode(read(key))[0]
    except ClientError as e:
        if e.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            raise Permanent("IMAGE_READ_ERROR")
        raise
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        raise Permanent("IMAGE_READ_ERROR")


def preview(im, key):
    thumb = im.copy()
    thumb.thumbnail((512, 512))
    thumb.info.clear()
    buf = io.BytesIO()
    thumb.save(buf, "WEBP", quality=84)
    target = key.replace("/original", "/preview.webp")
    put(target, buf.getvalue(), "image/webp")
    return target


def video(c, msg):
    movie = c.execute(
        "select * from timelapses where task_id=%s for update", (msg["task_id"],)
    ).fetchone()
    frames = c.execute(
        "select p.storage_key from photos p join timelapse_photos t on t.photo_id=p.id where t.timelapse_id=%s and p.cactus_id=%s order by position for share",
        (movie["id"], movie["cactus_id"]),
    ).fetchall()
    if len(frames) != movie["photo_count"]:
        raise Permanent("IMAGE_READ_ERROR")
    fmt = msg.get("format", "mp4")  # Older queued tasks omitted the format.
    if fmt not in ("gif", "mp4") or not movie["storage_key"].endswith("." + fmt):
        raise Permanent("INVALID_FORMAT")
    if fmt == "gif":
        if not 1 <= len(frames) <= 5:
            raise Permanent("INVALID_PHOTO_SELECTION")
        images = []
        for row in frames:
            image = ImageOps.pad(
                picture(row["storage_key"]), (720, 540), color="#171b18"
            )
            image.info.clear()
            images.append(image.quantize(colors=256))
        stream = io.BytesIO()
        images[0].save(
            stream,
            format="GIF",
            save_all=True,
            append_images=images[1:],
            loop=0,
            duration=1000,
            disposal=2,
            optimize=False,
        )
        put(movie["storage_key"], stream.getvalue(), "image/gif")
        return dict(timelapse_id=str(movie["id"]), format=fmt)
    with tempfile.TemporaryDirectory() as tmp:
        for i, row in enumerate(frames):
            im = picture(row["storage_key"])
            ImageOps.pad(im, (1280, 720), color="#171b18").save(
                Path(tmp) / f"{i:03}.jpg", quality=95
            )
        result = subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-framerate",
                "1",
                "-i",
                "%03d.jpg",
                "-vf",
                "fps=15",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "out.mp4",
            ],
            cwd=tmp,
            capture_output=True,
            timeout=600,
        )
        if result.returncode:
            log.error("task_id=%s ffmpeg=%r", msg["task_id"], result.stderr[-300:])
            raise Permanent("VIDEO_ENCODING_ERROR")
        put(movie["storage_key"], (Path(tmp) / "out.mp4").read_bytes(), "video/mp4")
    return dict(timelapse_id=str(movie["id"]))


def ml(c, msg):
    from vision import analyze

    im = picture(msg["storage_key"])

    def previous():
        for ref in msg["compare_photos"]:
            if c.execute(
                "select 1 from photos where id=%s and cactus_id=%s and storage_key=%s for share",
                (ref["photo_id"], msg["cactus_id"], ref["storage_key"]),
            ).fetchone():
                yield picture(ref["storage_key"])

    refs = previous()
    species = {x["name"]: x["id"] for x in c.execute("select * from species")}
    result = analyze(im, msg, refs, species)
    key = preview(im, msg["storage_key"])
    c.execute("update photos set preview_key=%s where id=%s", (key, msg["photo_id"]))
    c.execute(
        "insert into analyses(task_id,photo_id,result) values(%s,%s,%s)",
        (msg["task_id"], msg["photo_id"], Jsonb(result)),
    )
    return result


def process(kind, msg, delivery):
    tid = msg["task_id"]
    start = time.monotonic()
    with db() as c:
        record = c.execute(
            "select payload from task_outbox where task_id=%s", (tid,)
        ).fetchone()
        if not record or record["payload"] != msg:
            log.warning("task_id=%s code=UNEXPECTED_MESSAGE", tid)
            return True
        if (record["payload"]["task_type"] == "timelapse_creation") != (
            kind == "video"
        ):
            log.warning("task_id=%s code=INVALID_QUEUE", tid)
            return True
        task = c.execute(
            "update tasks set status='processing',started_at=now(),attempts=attempts+1 where id=%s and status not in ('completed','failed') returning request_id,attempts",
            (tid,),
        ).fetchone()
        if not task:
            return True
    try:
        with db() as c:
            row = c.execute(
                "select status from tasks where id=%s for update", (tid,)
            ).fetchone()
            if not row or row["status"] in ["completed", "failed"]:
                return True
            result = (video if kind == "video" else ml)(c, record["payload"])
            c.execute(
                "update tasks set result=%s,status='completed',completed_at=now(),error=null where id=%s",
                (Jsonb(result), tid),
            )
        return True
    except Exception as e:
        permanent = isinstance(e, Permanent) or getattr(e, "errno", 0) == 28
        failed = permanent or delivery >= 3
        code = (
            str(e)
            if isinstance(e, Permanent)
            else "DISK_FULL"
            if permanent
            else "PROCESSING_ERROR"
        )
        log.error("task_id=%s code=%s exception=%s", tid, code, type(e).__name__)
        with db() as c:
            c.execute(
                "update tasks set status=%s,error=%s,completed_at=case when %s then now() end where id=%s and status!='completed'",
                (
                    "failed" if failed else "retrying",
                    Jsonb(
                        dict(
                            code=code,
                            message="Не удалось прочитать фото"
                            if code == "IMAGE_READ_ERROR"
                            else "Не удалось обработать задачу",
                        )
                    ),
                    failed,
                    tid,
                ),
            )
        return permanent
    finally:
        log.info(
            "request_id=%s task_id=%s duration=%.3f",
            task["request_id"],
            tid,
            time.monotonic() - start,
        )


def consume(kind):
    url = queue_url(kind)
    seconds = 300 if kind == "ml" else 1800
    for item in queue.receive_message(
        QueueUrl=url,
        WaitTimeSeconds=10,
        MaxNumberOfMessages=1,
        AttributeNames=["ApproximateReceiveCount"],
    ).get("Messages", []):
        handle = dict(QueueUrl=url, ReceiptHandle=item["ReceiptHandle"])
        done = threading.Event()

        def heartbeat():
            while not done.wait(seconds / 3):
                try:
                    queue.change_message_visibility(**handle, VisibilityTimeout=seconds)
                except Exception:
                    log.warning("worker=%s code=HEARTBEAT_FAILED", kind)

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            ack = process(
                kind,
                json.loads(item["Body"]),
                int(item["Attributes"]["ApproximateReceiveCount"]),
            )
        finally:
            done.set()
            thread.join()
        if ack:
            queue.delete_message(**handle)
        else:
            queue.change_message_visibility(**handle, VisibilityTimeout=10)


def previews():
    with db() as c:
        p = c.execute(
            "select * from photos where preview_key is null and upload_status='uploaded' and purpose='condition_analysis' order by uploaded_at limit 1 for update skip locked"
        ).fetchone()
        if p:
            key = preview(picture(p["storage_key"]), p["storage_key"])
            c.execute("update photos set preview_key=%s where id=%s", (key, p["id"]))


def loop(kind):
    while True:
        try:
            if kind == "maintenance":
                maintenance()
                time.sleep(5)
            elif kind == "publisher":
                if not publish():
                    time.sleep(0.6)
            elif kind == "preview":
                previews()
                time.sleep(3)
            else:
                consume(kind)
        except Exception as e:
            log.error(
                "worker=%s exception=%s code=%s",
                kind,
                type(e).__name__,
                getattr(e, "response", {}).get("Error", {}).get("Code"),
            )
            time.sleep(4)


if __name__ == "__main__":
    if sys.argv[1] == "publisher":
        threading.Thread(target=loop, args=("maintenance",), daemon=True).start()
    if sys.argv[1] == "ml":
        threading.Thread(target=loop, args=("preview",), daemon=True).start()
    loop(sys.argv[1])
