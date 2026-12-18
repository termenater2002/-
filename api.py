import psycopg
import hashlib, secrets, time, threading
from collections import defaultdict, deque
from datetime import timedelta
from uuid import UUID, uuid4
import jwt, argon2
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, FileResponse
from fastapi.encoders import jsonable_encoder
from starlette.concurrency import run_in_threadpool
from botocore.exceptions import ClientError, BotoCoreError
from email_validator import validate_email, EmailNotValidError
from psycopg.types.json import Jsonb
from common import db, now, log, env, s3, bucket, put, read, decode, Image, json

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
secret = env["JWT_KEY"]
hasher = argon2.PasswordHasher()
limit_bytes = 10 * 1024**2
rates = defaultdict(deque)
decode_slots = threading.Semaphore(2)
auth_slots = threading.Semaphore(3)


class Error(Exception):
    def __init__(self, status, code, message, details=None):
        self.status = status
        self.body = dict(code=code, message=message, details=details)


def check(ok, field="body"):
    if not ok:
        raise Error(400, "VALIDATION_ERROR", "Проверьте поля запроса", [field])


def uid(value):
    try:
        return UUID(str(value))
    except ValueError:
        check(False, "UUID")


def invalid():
    raise Error(422, "INVALID_PHOTO_SELECTION", "Проверьте выбранные снимки и профиль")


def unauthorized():
    raise Error(401, "AUTHENTICATION_REQUIRED", "Войдите в аккаунт")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def signed(key):
    return s3.generate_presigned_url(
        "get_object", Params=dict(Bucket=bucket, Key=key), ExpiresIn=900
    )


def season():
    return ("winter", "spring", "summer", "autumn")[now().month % 12 // 3]


def token(data):
    return jwt.encode(data, secret, algorithm="HS256")


def unpack(value):
    try:
        return jwt.decode(value, secret, algorithms=["HS256"])
    except jwt.InvalidTokenError:
        return {}


def one(c, q, *args):
    return c.execute(q, args).fetchone()


def auth(c, path, b, header):
    if path in ["auth/register", "auth/login"]:
        check(isinstance(b.get("email"), str), "email")
        password = b.get("password")
        check(isinstance(password, str) and 8 <= len(password) <= 256, "password")
        try:
            mail = validate_email(
                b.get("email", ""), check_deliverability=False
            ).normalized.lower()
        except (EmailNotValidError, TypeError):
            check(False, "email")
        with auth_slots:
            if path.endswith("register"):
                user = one(
                    c,
                    "insert into users(email,password_hash) values(%s,%s) on conflict do nothing returning id user_id,email,created_at",
                    mail,
                    hasher.hash(password),
                )
                if not user:
                    raise Error(409, "EMAIL_EXISTS", "Этот адрес уже зарегистрирован")
            else:
                user = one(
                    c,
                    "select id user_id,email,created_at,password_hash from users where email=%s",
                    mail,
                )
                if not user:
                    unauthorized()
                try:
                    hasher.verify(user.pop("password_hash"), password)
                except argon2.exceptions.VerifyMismatchError:
                    unauthorized()
    elif path == "auth/refresh":
        check(isinstance(b.get("refresh_token"), str), "refresh_token")
        user = one(
            c,
            "update user_sessions s set revoked=true from users u where s.user_id=u.id and token_hash=%s and not revoked and expires_at>now() returning u.id user_id,email,u.created_at",
            digest(b["refresh_token"]),
        )
        if not user:
            unauthorized()
    else:
        claims = (
            unpack(header.removeprefix("Bearer "))
            if header.startswith("Bearer ")
            else {}
        )
        if not claims.get("sid"):
            unauthorized()
        user = one(
            c,
            "select u.id user_id,u.email,u.created_at from users u join user_sessions s on u.id=s.user_id where s.id=%s and not revoked and expires_at>now()",
            claims["sid"],
        )
        if not user:
            unauthorized()
        if path == "auth/logout":
            c.execute(
                "update user_sessions set revoked=true where id=%s", (claims["sid"],)
            )
        return user
    refresh = secrets.token_urlsafe(48)
    sid = one(
        c,
        "insert into user_sessions(user_id,token_hash,expires_at) values(%s,%s,now()+interval '30 days') returning id",
        user["user_id"],
        digest(refresh),
    )
    return dict(
        user=user,
        tokens=dict(
            access_token=token(
                dict(sid=str(sid["id"]), exp=now() + timedelta(minutes=30))
            ),
            refresh_token=refresh,
            token_type="Bearer",
            expires_in=1800,
        ),
    )


def own(c, table, key, user, lock=False):
    row = one(
        c,
        f"select * from {table} where id=%s" + (" for update" if lock else ""),
        uid(key),
    )
    if not row:
        raise Error(404, "RESOURCE_NOT_FOUND", "Запись не найдена")
    if row["user_id"] != user:
        raise Error(403, "ACCESS_DENIED", "Нет доступа")
    return row


def page(c, query, args, params, date="created_at"):
    n = params.get("limit", "20")
    check(n.isascii() and n.isdigit() and len(n) <= 3 and 1 <= int(n) <= 100, "limit")
    n = int(n)
    if params.get("cursor"):
        cursor = unpack(params["cursor"])
        check("date" in cursor and "id" in cursor, "cursor")
        query += f" and ({date},id)<(%s,%s)"
        args.extend([cursor["date"], cursor["id"]])
    rows = c.execute(
        query + f" order by {date} desc,id desc limit %s", args + [n + 1]
    ).fetchall()
    after = (
        token(dict(date=rows[n - 1][date].isoformat(), id=str(rows[n - 1]["id"])))
        if len(rows) > n
        else None
    )
    return dict(items=rows[:n], next_cursor=after)


def schedule(c, user, rid, kind, cactus, photo=None, **extra):
    task = uuid4()
    if photo and one(
        c,
        "select id from tasks where photo_id=%s and task_type=%s and status not in ('failed','completed')",
        photo,
        kind,
    ):
        raise Error(409, "TASK_ALREADY_RUNNING", "Обработка уже запущена")
    c.execute(
        "insert into tasks(id,user_id,request_id,task_type,cactus_id,photo_id) values(%s,%s,%s,%s,%s,%s)",
        (task, user, rid, kind, cactus, photo),
    )
    msg = dict(
        task_id=task, task_type=kind, cactus_id=cactus, created_at=now(), **extra
    )
    if photo:
        msg.update(
            photo_id=photo,
            model_version="dinov2-small-linear-1"
            if kind == "species_recognition"
            else "u2netp-orb-2",
        )
    c.execute(
        "insert into task_outbox values(%s,%s)", (task, Jsonb(jsonable_encoder(msg)))
    )
    log.info("request_id=%s task_id=%s pending", rid, task)
    return dict(task_id=task, task_type=kind, status="pending_publish")


def upload(c, u, b):
    size = b.get("file_size_bytes")
    mime = b.get("content_type")
    purpose = b.get("purpose")
    check(type(size) == int and size > 0, "file_size_bytes")
    check(purpose in ["species_recognition", "condition_analysis"], "purpose")
    if size > limit_bytes:
        raise Error(422, "FILE_TOO_LARGE", "Максимум 10 МБ")
    if mime not in ["image/png", "image/jpeg", "image/webp"]:
        raise Error(422, "INVALID_FILE_FORMAT", "Выберите JPEG, PNG или WebP")
    cid = b.get("cactus_id")
    if cid is not None:
        own(c, "cacti", cid, u, True)
    pid = uuid4()
    key = f"users/{u}/photos/{pid}/original"
    c.execute(
        "insert into photos(id,user_id,cactus_id,purpose,storage_key,file_size_bytes,content_type) values(%s,%s,%s,%s,%s,%s,%s)",
        (pid, u, cid, purpose, key, size, mime),
    )
    c.execute(
        "insert into cleanup(key,due) values(%s,now()+interval '16 minutes')",
        (key + ".incoming",),
    )
    fields = {"Content-Type": mime}
    form = s3.generate_presigned_post(
        bucket,
        key + ".incoming",
        Fields=fields.copy(),
        Conditions=[fields, ["content-length-range", size, size]],
        ExpiresIn=900,
    )
    return dict(
        photo_id=pid,
        upload_status="waiting_for_upload",
        upload=dict(method="POST", expires_at=now() + timedelta(minutes=15), **form),
    )


def complete(c, u, rid, p):
    pid = p["id"]
    if p["upload_status"] == "uploaded":
        task = one(
            c,
            "select id task_id,task_type,status from tasks where photo_id=%s and task_type='species_recognition'",
            pid,
        )
        return dict(photo_id=pid, upload_status="uploaded", task=task)
    key = p["storage_key"]
    incoming = key + ".incoming"
    try:
        data = read(incoming)
        with decode_slots:
            mime = decode(data)[1]
        if mime != p["content_type"] or len(data) != p["file_size_bytes"]:
            raise ValueError()
    except (
        ClientError,
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
    ) as e:
        if (
            isinstance(e, ClientError)
            and e.response["ResponseMetadata"]["HTTPStatusCode"] != 404
        ):
            raise
        c.execute("update photos set upload_status='invalid' where id=%s", (pid,))
        c.execute("update cleanup set due=now() where key=%s", (incoming,))
        c.commit()
        if isinstance(e, ClientError):
            raise Error(422, "FILE_NOT_UPLOADED", "Файл не загружен")
        raise Error(422, "INVALID_FILE_FORMAT", "Повреждён файл или неверный тип")
    put(key, data, mime)
    c.execute(
        "update photos set upload_status='uploaded',uploaded_at=clock_timestamp() where id=%s",
        (pid,),
    )
    c.execute("update cleanup set due=now() where key=%s", (incoming,))
    if p["cactus_id"]:
        c.execute(
            "update cacti set cover_photo_id=%s,version=version+1 where id=%s and cover_photo_id is null",
            (pid, p["cactus_id"]),
        )
    task = (
        schedule(
            c,
            u,
            rid,
            p["purpose"],
            p["cactus_id"],
            pid,
            storage_key=key,
            compare_photos=[],
        )
        if p["purpose"] == "species_recognition"
        else None
    )
    return dict(photo_id=pid, upload_status="uploaded", task=task)


def handle(c, u, rid, m, path, b, params):
    parts = path.split("/")
    root = parts[0]
    if (
        len(parts) > 3
        or any(not part for part in parts)
        or (len(parts) == 3 and root not in ("photos", "cacti"))
    ):
        raise Error(404, "RESOURCE_NOT_FOUND", "Путь не найден")
    action = parts[2] if len(parts) == 3 else ""
    key = parts[1] if len(parts) > 1 else ""
    if m == "GET" and path == "species":
        return page(
            c,
            "select id,id species_id,name,created_at from species where name ilike %s",
            ["%" + params.get("query", "") + "%"],
            params,
        )
    if path == "photos/upload-url" and m == "POST":
        return upload(c, u, b)
    if path == "cacti" and m == "GET":
        return page(
            c,
            "select *,id cactus_id,(select name from species where id=species_id) species_name from cacti where user_id=%s",
            [u],
            params,
        )
    if path == "notifications/refresh" and m == "POST":
        c.execute(
            "insert into notifications(user_id,cactus_id,template_id,season) select user_id,c.id,t.id, t.season from cacti c join recommendation_templates t using(species_id) where user_id=%s and season=%s on conflict do nothing",
            (u, season()),
        )
        return dict(ok=True)
    if path == "notifications" and m == "GET":
        return page(
            c,
            "select *,id notification_id,'informational' type,(select body from recommendation_templates where id=template_id) text,(select name from cacti where id=cactus_id) name from notifications where user_id=%s",
            [u],
            params,
        )
    if root == "notifications" and m == "PATCH" and key:
        own(c, root, key, u)
        return one(
            c,
            "update notifications set is_read=true where id=%s returning id notification_id,is_read",
            key,
        )
    if root == "tasks" and m == "GET" and key:
        t = own(c, root, key, u)
        return dict(t, task_id=t["id"])
    if root == "photos" and key:
        p = own(c, root, key, u, m != "GET")
        pid = p["id"]
        cid = p["cactus_id"]
        if m == "DELETE" and not action:
            c.execute("delete from photos where id=%s", (pid,))
            return dict(deleted=True)
        if action == "complete" and m == "POST":
            return complete(c, u, rid, p)
        if action == "status" and m == "GET":
            return dict(
                photo_id=pid,
                upload_status=p["upload_status"],
                tasks=c.execute(
                    "select id task_id,task_type,status from tasks where photo_id=%s order by created_at desc",
                    (pid,),
                ).fetchall(),
            )
        if p["upload_status"] != "uploaded":
            raise Error(422, "FILE_NOT_UPLOADED", "Снимок ещё не загружен")
        if action == "access-url" and m == "GET":
            return dict(
                photo_id=pid,
                url=signed(p["storage_key"]),
                preview_url=signed(p["preview_key"]) if p["preview_key"] else None,
                expires_at=now() + timedelta(minutes=15),
            )
        if action == "analysis" and m == "POST":
            if not cid:
                invalid()
            ids = b.get("compare_with_photo_ids")
            check(ids is None or isinstance(ids, list), "compare_with_photo_ids")
            if ids is not None and len(ids) > 3:
                invalid()
            prev = c.execute(
                "select id photo_id,storage_key from photos where user_id=%s and cactus_id=%s and uploaded_at<%s and (%s::uuid[] is null or id=any(%s::uuid[])) order by uploaded_at desc,id desc limit 3",
                (u, cid, p["uploaded_at"], ids, [uid(i) for i in ids] if ids else []),
            ).fetchall()
            if ids is not None and len(prev) != len(ids):
                invalid()
            return schedule(
                c,
                u,
                rid,
                "condition_analysis",
                cid,
                pid,
                storage_key=p["storage_key"],
                compare_photos=prev,
            )
    if root == "cacti":
        current = own(c, root, key, u, m != "GET") if key else {}
        cid = current.get("id")
        if (m == "POST" and path == "cacti") or (m == "PATCH" and cid and not action):
            name = b.get("name", current.get("name"))
            check(isinstance(name, str) and 1 <= len(name.strip()) <= 100, "name")
            sid = b.get("species_id", current.get("species_id"))
            if sid is not None:
                check(
                    one(c, "select id from species where id=%s", uid(sid)), "species_id"
                )
            cover = b.get(
                "cover_photo_id" if cid else "photo_id", current.get("cover_photo_id")
            )
            if cover is not None:
                photo = own(c, "photos", cover, u, True)
                if photo["upload_status"] != "uploaded" or photo["cactus_id"] != cid:
                    invalid()
            if cid:
                check(type(b.get("expected_version")) == int, "expected_version")
                if b["expected_version"] != current["version"]:
                    raise Error(
                        409, "VERSION_CONFLICT", "Профиль изменён. Обновите страницу."
                    )
                return one(
                    c,
                    "update cacti set name=%s,species_id=%s,cover_photo_id=%s,version=version+1 where id=%s returning *,id cactus_id",
                    name.strip(),
                    sid,
                    cover,
                    cid,
                )
            row = one(
                c,
                "insert into cacti(user_id,name,species_id,cover_photo_id) values(%s,%s,%s,%s) returning *,id cactus_id",
                u,
                name.strip(),
                sid,
                cover,
            )
            if cover:
                c.execute(
                    "update photos set cactus_id=%s where id=%s", (row["id"], cover)
                )
            return row
        if cid and m == "DELETE" and not action:
            c.execute("delete from cacti where id=%s", (cid,))
            return dict(deleted=True)
        if cid and m == "GET":
            if not action:
                return dict(current, cactus_id=cid)
            if action == "history":
                return page(
                    c,
                    "select id,id photo_id,uploaded_at,(select id from tasks where photo_id=photos.id and task_type='condition_analysis' order by created_at desc limit 1) analysis_id from photos where upload_status='uploaded' and cactus_id=%s",
                    [cid],
                    params,
                    "uploaded_at",
                )
            if action == "recommendations":
                sid = current["species_id"]
                return dict(
                    cactus_id=cid,
                    species_id=sid,
                    season=season(),
                    items=c.execute(
                        "select category,title,body text from recommendation_templates where species_id=%s and season=%s",
                        (sid, season()),
                    ).fetchall(),
                )
            if action == "timelapses":
                return page(
                    c,
                    "select id,id timelapse_id,task_id,created_at,photo_count,right(storage_key,3) as format,(select status from tasks where id=task_id) status from timelapses where cactus_id=%s",
                    [cid],
                    params,
                )
        if action == "timelapses" and m == "POST":
            ids = b.get("photo_ids")
            check(isinstance(ids, list), "photo_ids")
            fmt = b.get("format", "mp4")
            check(fmt in ("mp4", "gif"), "format")
            if fmt == "gif" and not 1 <= len(ids) <= 5:
                raise Error(
                    422, "INVALID_PHOTO_SELECTION", "Для GIF выберите от 1 до 5 снимков"
                )
            if fmt == "mp4" and len(ids) < 2:
                raise Error(422, "INSUFFICIENT_PHOTOS", "Выберите минимум два снимка")
            if len(ids) > 60:
                invalid()
            rows = c.execute(
                "select id from photos where id=any(%s) and cactus_id=%s and user_id=%s and upload_status='uploaded' order by uploaded_at,id for share",
                ([uid(i) for i in ids], cid, u),
            ).fetchall()
            if len(rows) != len(ids):
                invalid()
            video = uuid4()
            task = schedule(
                c,
                u,
                rid,
                "timelapse_creation",
                cid,
                timelapse_id=video,
                format=fmt,
                photo_ids=[x["id"] for x in rows],
            )
            c.execute(
                "insert into timelapses(id,cactus_id,user_id,task_id,storage_key,photo_count) values(%s,%s,%s,%s,%s,%s)",
                (
                    video,
                    cid,
                    u,
                    task["task_id"],
                    f"timelapses/{u}/{video}.{fmt}",
                    len(ids),
                ),
            )
            for i, x in enumerate(rows):
                c.execute(
                    "insert into timelapse_photos values(%s,%s,%s)", (video, x["id"], i)
                )
            return dict(task, timelapse_id=video, format=fmt)
    if root == "timelapses" and key:
        v = own(c, root, key, u)
        if m == "DELETE":
            c.execute("delete from tasks where id=%s", (v["task_id"],))
            return dict(deleted=True)
        if m == "GET":
            t = own(c, "tasks", v["task_id"], u)
            ready = t["status"] == "completed"
            storage = v.pop("storage_key")
            fmt = storage.rsplit(".", 1)[-1]
            return dict(
                v,
                timelapse_id=v["id"],
                status=t["status"],
                completed_at=t["completed_at"],
                error=t["error"],
                format=fmt,
                video_url=signed(storage) if ready and fmt == "mp4" else None,
                gif_url=signed(storage) if ready and fmt == "gif" else None,
                url_expires_at=now() + timedelta(minutes=15) if ready else None,
            )
    raise Error(404, "RESOURCE_NOT_FOUND", "Путь не найден")


def dispatch(req, path, b, rid):
    m = req.method
    with db() as c:
        auth_path = path if m == "POST" and path.startswith("auth/") else ""
        user = auth(c, auth_path, b, req.headers.get("authorization", ""))
        if auth_path in [
            "auth/register",
            "auth/login",
            "auth/refresh",
            "auth/logout",
        ] or (path == "users/me" and m == "GET"):
            return user
        u = user["user_id"]
        save = m == "POST" and (
            path in ["cacti", "photos/upload-url"]
            or path.endswith(("/analysis", "/timelapses"))
        )
        if save:
            key = req.headers.get("idempotency-key", "")
            check(0 < len(key) <= 200, "Idempotency-Key")
            fingerprint = digest(path + json.dumps(b, sort_keys=True))
            c.execute("select pg_advisory_xact_lock(hashtext(%s))", (str(u) + key,))
            prev = one(
                c,
                "select * from idempotency_records where user_id=%s and key=%s and created_at>now()-interval '24 hours'",
                u,
                key,
            )
            if prev:
                if prev["hash"] != fingerprint:
                    raise Error(
                        409,
                        "IDEMPOTENCY_KEY_REUSED",
                        "Ключ уже использован для другого запроса",
                    )
                return prev["response"]
        result = jsonable_encoder(handle(c, u, rid, m, path, b, req.query_params))
        if save:
            c.execute(
                "insert into idempotency_records values(%s,%s,%s,%s,now()) on conflict(user_id,key) do update set response=excluded.response,hash=excluded.hash,created_at=now()",
                (u, key, fingerprint, Jsonb(result)),
            )
        return result


@app.api_route("/api/v1/{path:path}", methods=["GET", "POST", "PATCH", "DELETE"])
async def api(req: Request, path: str):
    rid = str(uuid4())
    start = time.monotonic()
    headers = {"X-Request-ID": rid, "Cache-Control": "no-store"}
    try:
        client = (
            req.headers.get("x-forwarded-for", req.client.host).split(",")[-1].strip()
        )
        if len(rates) > 4096:
            for address in list(rates):
                if not rates[address] or rates[address][-1] < start - 60:
                    rates.pop(address, None)
            if len(rates) > 4096:
                client = "overflow"
        hits = rates[(client, path.startswith("auth/"))]
        while hits and hits[0] < start - 60:
            hits.popleft()
        if len(hits) >= (30 if path.startswith("auth/") else 900):
            raise Error(429, "RATE_LIMIT_EXCEEDED", "Слишком много запросов")
        hits.append(start)
        raw = bytearray()
        async for part in req.stream():
            if len(raw) + len(part) > 2500000:
                raise Error(413, "REQUEST_TOO_LARGE", "Слишком большой запрос")
            raw.extend(part)
        if (
            raw
            and req.headers.get("content-type", "").split(";")[0] != "application/json"
        ):
            raise Error(415, "UNSUPPORTED_MEDIA_TYPE", "Используйте JSON")
        try:
            b = json.loads(raw or "{}", parse_constant=lambda _: check(False))
            check("\\u0000" not in json.dumps(b))
            json.dumps(b, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (ValueError, RecursionError):
            check(False)
        check(isinstance(b, dict))
        result = await run_in_threadpool(dispatch, req, path, b, rid)
        job = (
            (result.get("task") or result).get("task_id")
            if req.method == "POST"
            else None
        )
        if job:
            headers["Location"] = f"/api/v1/tasks/{job}"
        return JSONResponse(jsonable_encoder(result), 202 if job else 200, headers)
    except Error as e:
        err = e
    except Exception as e:
        log.error("request_id=%s exception=%s", rid, type(e).__name__)
        if isinstance(e, (psycopg.OperationalError, ClientError, BotoCoreError)):
            err = Error(503, "SERVICE_UNAVAILABLE", "Сервис временно недоступен")
        else:
            err = Error(500, "INTERNAL_ERROR", "Ошибка обработки запроса")
    finally:
        log.info("request_id=%s duration=%.3f", rid, time.monotonic() - start)
    if err.status in (429, 503):
        headers["Retry-After"] = "10"
    log.warning("request_id=%s code=%s", rid, err.body["code"])
    return JSONResponse(dict(error=err.body, request_id=rid), err.status, headers)


@app.get("/")
def home():
    return FileResponse(
        "index.html",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Cache-Control": "no-cache",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self' https://storage.yandexcloud.net; media-src https://storage.yandexcloud.net; img-src 'self' https://storage.yandexcloud.net",
        },
    )
