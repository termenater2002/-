import json
from infra import yc, folder, payload, ensure

sa = ensure("iam service-account", "cactus-deploy")["id"]
yc(
    "resource-manager folder add-access-binding",
    folder,
    "--role",
    "monium.telemetry.writer",
    "--subject",
    "serviceAccount:" + sa,
)
values = payload()
if "MONIUM" not in values:
    key = yc(
        "iam api-key create",
        "--service-account-id",
        sa,
        "--scopes",
        "yc.monium.telemetry.write",
    )
    values["MONIUM"] = key["secret"]
    yc(
        "lockbox secret add-version",
        "--name",
        "cactus",
        "--payload",
        "-",
        data=json.dumps([dict(key=k, text_value=v) for k, v in values.items()]),
    )
print("telemetry credentials ready")
