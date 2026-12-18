import subprocess
from yandex.cloud.monitoring.v3 import (
    dashboard_service_pb2 as pb,
    dashboard_service_pb2_grpc as rpc,
)
import grpc
from infra import folder

iam = subprocess.check_output(["yc", "iam", "create-token"]).decode().strip()
channel = grpc.secure_channel(
    "monitoring.api.cloud.yandex.net:443",
    grpc.composite_channel_credentials(
        grpc.ssl_channel_credentials(), grpc.access_token_call_credentials(iam)
    ),
)
client = rpc.DashboardServiceStub(channel)
req = pb.CreateDashboardRequest(
    folder_id=folder, name="cactus-health", title="Помощник растений · контроль порогов"
)
for i, (metric, title, limit) in enumerate(
    [
        ("ml_seconds", "Очередь ML · секунды", 300),
        ("video_seconds", "Очередь видео · секунды", 900),
        ("failures", "Ошибки за 15 минут · %", 5),
        ("disk", "Диск ВМ · %", 80),
        ("connections", "Подключения PostgreSQL · %", 80),
    ]
):
    widget = req.widgets.add()
    widget.position.x = i % 2 * 18
    widget.position.y = i // 2 * 10
    widget.position.w = 18
    widget.position.h = 10
    chart = widget.chart
    chart.id = "cactus" + str(i)
    chart.title = f"{title} · порог {limit}"
    chart.visualization_settings.type = 1
    chart.queries.targets.add(
        name="A",
        text_mode=True,
        query='{project="folder__'
        + folder
        + '",service="cactus",name="cactus.'
        + metric
        + '"}',
    )
    chart.thresholds.show_mode = 1
    chart.thresholds.items.add(color="#e85432", value=limit)
summary = req.widgets.add()
summary.position.x = 18
summary.position.y = 20
summary.position.w = 18
summary.position.h = 10
summary.chart.id = "alerts"
summary.chart.title = "Предупреждения · 1 — превышен порог, 0 — норма"
summary.chart.visualization_settings.type = 1
summary.chart.display_legend = True
summary.chart.queries.targets.add(
    name="A",
    text_mode=True,
    query='{project="folder__' + folder + '",service="cactus",name="cactus.alert.*"}',
)
for dashboard in client.List(
    pb.ListDashboardsRequest(folder_id=folder), timeout=15
).dashboards:
    if dashboard.name == req.name:
        current = client.Get(
            pb.GetDashboardRequest(dashboard_id=dashboard.id), timeout=15
        )
        if len(current.widgets) == 5:
            update = pb.UpdateDashboardRequest(
                dashboard_id=current.id,
                etag=current.etag,
                name=req.name,
                title=req.title,
                widgets=req.widgets,
            )
            client.Update(update, timeout=15)
        print(dashboard.id)
        break
else:
    result = client.Create(req, timeout=20)
    if not result.done or result.HasField("error"):
        raise RuntimeError(result.error.message or result.id)
    print(result.id)
