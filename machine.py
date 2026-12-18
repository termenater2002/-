from pathlib import Path
from infra import bucket, ensure, state, yc

sa = ensure("iam service-account", "cactus-deploy")["id"]
registry = yc("container registry get", "cactus")["id"]
lock = yc("lockbox secret get", "--name", "cactus")["id"]
for kind, key, role in [
    ("lockbox secret", lock, "lockbox.payloadViewer"),
    ("container registry", registry, "container-registry.images.pusher"),
]:
    yc(
        kind + " add-access-binding",
        key,
        "--role",
        role,
        "--subject",
        "serviceAccount:" + sa,
    )
dbhost = yc("managed-postgresql hosts list", "--cluster-name", "cactus")[0]["name"]
script = (
    Path("bootstrap.sh")
    .read_text()
    .replace("ADMIN_KEY", Path(".deploy/admin.pub").read_text().strip())
    .replace("REG_ID", registry)
    .replace("BUCKET_NAME", bucket)
    .replace("SECRET_ID", lock)
    .replace("DB_HOST", dbhost)
)
(state / "init").write_text(script)
app = yc("vpc security-group get", "cactus-app")["id"]
vm = ensure(
    "compute instance",
    "cactus",
    "--zone",
    "ru-central1-d",
    "--platform",
    "standard-v3",
    "--cores",
    "2",
    "--core-fraction",
    "100",
    "--memory",
    "4GB",
    "--create-boot-disk",
    "image-folder-id=standard-images,image-family=ubuntu-2404-lts,type=network-hdd,size=20GB",
    "--network-interface",
    f"subnet-name=cactus-d,nat-ip-version=ipv4,security-group-ids={app},ipv4-address=10.10.3.10",
    "--service-account-id",
    sa,
    "--metadata",
    "release=none",
    "--metadata-from-file",
    "user-data=.deploy/init",
)
(state / "ip").write_text(
    vm["network_interfaces"][0]["primary_v4_address"]["one_to_one_nat"]["address"]
)
