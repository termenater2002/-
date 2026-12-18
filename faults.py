"""Run with no external networking against a disposable PostgreSQL."""

import os, uuid, subprocess, tempfile
from unittest.mock import patch

assert os.environ["DATABASE_URL"] == "postgresql://postgres@127.0.0.1/postgres"
assert os.environ["BUCKET"] == "fault-check"
import common, worker, api, psycopg
from PIL import Image
from botocore.exceptions import EndpointConnectionError

common.init()
uid = uuid.uuid4()
with common.db() as c:
    c.execute(
        "insert into users(id,email,password_hash) values(%s,'fault@example.com','disabled')",
        (uid,),
    )
    cid = c.execute(
        "insert into cacti(user_id,name) values(%s,'isolated') returning id", (uid,)
    ).fetchone()["id"]
    ids = [uuid.uuid4(), uuid.uuid4()]
    for pid in ids:
        c.execute(
            "insert into photos(id,cactus_id,user_id,storage_key,upload_status,uploaded_at) values(%s,%s,%s,%s,'uploaded',now())",
            (pid, cid, uid, str(pid)),
        )


def task():
    with common.db() as c:
        result = api.handle(
            c,
            uid,
            uuid.uuid4(),
            "POST",
            f"cacti/{cid}/timelapses",
            dict(photo_ids=[str(i) for i in ids]),
            {},
        )
        return c.execute(
            "select payload from task_outbox where task_id=%s", (result["task_id"],)
        ).fetchone()["payload"]


def status(msg):
    with common.db() as c:
        return c.execute(
            "select status,error->>'code' code from tasks where id=%s",
            (msg["task_id"],),
        ).fetchone()


def expect(msg, code):
    assert worker.process("video", msg, 1)
    assert status(msg) == dict(status="failed", code=code), status(msg)
    print("PASS", code)


def database_failure():
    with patch.dict(
        os.environ, DATABASE_URL="postgresql://postgres@127.0.0.1:1/postgres"
    ):
        try:
            common.db()
        except psycopg.OperationalError:
            print("PASS unreachable DB")
        else:
            raise AssertionError()


database_failure()
try:
    with common.db() as c:
        c.execute("insert into cacti(name,user_id) values('rollback',%s)", (uid,))
        raise RuntimeError()
except RuntimeError:
    pass
with common.db() as c:
    assert not c.execute("select id from cacti where name='rollback'").fetchone()
print("PASS rollback")
with patch.object(worker, "read", return_value=b"broken"):
    expect(task(), "IMAGE_READ_ERROR")
with patch.object(
    worker, "picture", return_value=Image.effect_noise((1280, 720), 80).convert("RGB")
):
    with patch.dict(os.environ, TMPDIR="/limited"):
        tempfile.tempdir = None
        expect(task(), "DISK_FULL")
        tempfile.tempdir = None
    with patch.object(
        worker.subprocess,
        "run",
        return_value=subprocess.CompletedProcess([], 1, stderr=b"injected exit"),
    ):
        expect(task(), "VIDEO_ENCODING_ERROR")
    msg = task()
    with patch.object(
        worker,
        "put",
        side_effect=EndpointConnectionError(endpoint_url="http://127.0.0.1:1"),
    ):
        assert worker.process("video", msg, 1) is False
        assert status(msg)["status"] == "retrying"
    with patch.object(worker, "put") as put:
        assert worker.process("video", msg, 2)
        assert worker.process("video", msg, 3)
        assert put.call_count == 1 and status(msg)["status"] == "completed"
    print("PASS retry and duplicate")
try:
    worker.publish()
except EndpointConnectionError:
    with common.db() as c:
        assert (
            c.execute(
                "select count(*) n from task_outbox where published_at is null"
            ).fetchone()["n"]
            == 4
        )
    print("PASS unavailable queue")
else:
    raise AssertionError()
print("FAULT_CHECK_OK")
