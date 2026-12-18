import shutil, time, urllib.request, re
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from common import db, env


def export(kind, request):
    data = request.SerializeToString()
    headers = {
        "Authorization": "Api-Key " + env["MONIUM"],
        "x-monium-project": "folder__" + env["FOLDER"],
        "Content-Type": "application/x-protobuf",
    }
    req = urllib.request.Request(
        "https://ingest.monium.yandex.cloud/otlp/v1/" + kind, data=data, headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            print("monium", kind, r.status, flush=True)
    except urllib.error.HTTPError as error:
        print(
            "monium",
            kind,
            error.code,
            error.read(180).decode(errors="replace").replace(env["MONIUM"], "***"),
            flush=True,
        )
        raise SystemExit(1)


def resource(item):
    for k, v in [("service.name", "cactus"), ("deployment.environment", "production")]:
        item.resource.attributes.add(key=k).value.string_value = v


def send_logs(lines):
    req = ExportLogsServiceRequest()
    item = req.resource_logs.add()
    resource(item)
    records = item.scope_logs.add()
    for line in lines:
        entry = records.log_records.add(time_unix_nano=time.time_ns())
        entry.body.string_value = line
        entry.severity_text = (
            "ERROR" if "exception=" in line or "code=" in line else "INFO"
        )
        for k, v in re.findall(r"(task_id|request_id|code)=([a-zA-Z0-9_-]+)", line):
            entry.attributes.add(key=k).value.string_value = v
    if records.log_records:
        export("logs", req)


def metrics():
    with db() as c:
        gauges = c.execute("""select
  coalesce(max(extract(epoch from now()-created_at)) filter(where task_type!='timelapse_creation' and status in ('pending_publish','queued')),0) ml_seconds,
  coalesce(max(extract(epoch from now()-created_at)) filter(where task_type='timelapse_creation' and status in ('pending_publish','queued')),0) video_seconds,
  coalesce(100.0*count(*) filter(where status='failed' and completed_at>now()-interval '15 minutes')/nullif(count(*) filter(where completed_at>now()-interval '15 minutes'),0),0) failures
  from tasks""").fetchone()
        gauges["connections"] = c.execute(
            "select 100.0*count(*)/current_setting('max_connections')::integer as used from pg_stat_activity"
        ).fetchone()["used"]
    disk = shutil.disk_usage("/")
    gauges["disk"] = 100 * disk.used / disk.total
    req = ExportMetricsServiceRequest()
    item = req.resource_metrics.add()
    resource(item)
    series = item.scope_metrics.add()
    for name, threshold in dict(
        ml_seconds=300, video_seconds=900, failures=5, disk=80, connections=80
    ).items():
        val = float(gauges[name])
        series.metrics.add(name="cactus." + name).gauge.data_points.add(
            time_unix_nano=time.time_ns(), as_double=val
        )
        series.metrics.add(name="cactus.alert." + name).gauge.data_points.add(
            time_unix_nano=time.time_ns(), as_double=float(val > threshold)
        )
        if val > threshold:
            send_logs([f"code=THRESHOLD_EXCEEDED metric={name} value={val}"])
    export("metrics", req)


if __name__ == "__main__":
    import sys

    import json

    env["MONIUM"], env["FOLDER"], lines = json.load(sys.stdin)
    metrics()
    send_logs(lines or ["cactus telemetry online"])
