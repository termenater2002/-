import subprocess, json, secrets
from pathlib import Path

folder = "b1g1d1akaj34fqsj286i"
bucket = "cactus-" + folder
state = Path(".deploy")
state.mkdir(mode=0o700, exist_ok=True)


def yc(cmd, *args, data=None, optional=False):
    r = subprocess.run(
        ["yc", *cmd.split(), *args, "--folder-id", folder, "--format", "json"],
        input=data,
        text=True,
        capture_output=True,
    )
    if r.returncode:
        if optional and (
            "not found" in r.stderr.lower() or "notfound" in r.stderr.lower()
        ):
            return None
        print(
            r.stderr[:400]
            if not data and not "--user" in args
            else r.stderr.split("password")[0][:140]
        )
        raise RuntimeError(cmd.split()[0])
    return json.loads(r.stdout or "{}")


def ensure(kind, name, *args):
    found = yc(kind + " get", name, optional=True)
    if found:
        return found
    print("Creating", name, flush=True)
    return yc(kind + " create", "--name", name, *args)


def base():
    net = ensure("vpc network", "cactus")["id"]
    for i, z in enumerate("abd", 1):
        ensure(
            "vpc subnet",
            "cactus-" + z,
            "--network-id",
            net,
            "--zone",
            "ru-central1-" + z,
            "--range",
            f"10.10.{i}.0/24",
        )
    import urllib.request, ipaddress

    ip = str(
        ipaddress.ip_address(
            urllib.request.urlopen("https://api.ipify.org").read().decode().strip()
        )
    )
    app = ensure(
        "vpc security-group",
        "cactus-app",
        "--network-id",
        net,
        "--rule",
        "direction=egress,protocol=any,port=any,v4-cidrs=0.0.0.0/0",
        "--rule",
        f"direction=ingress,protocol=tcp,port=22,v4-cidrs={ip}/32",
        "--rule",
        "direction=ingress,protocol=tcp,port=8000,v4-cidrs=198.19.0.0/16",
    )["id"]
    db = ensure(
        "vpc security-group",
        "cactus-db",
        "--network-id",
        net,
        "--rule",
        "direction=ingress,protocol=tcp,port=6432,security-group-id=" + app,
    )["id"]
    key = state / "admin"
    if not key.exists():
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True
        )
    if not yc("lockbox secret get", "--name", "cactus", optional=True):
        yc(
            "lockbox secret create",
            "--name",
            "cactus",
            "--payload",
            "-",
            data=json.dumps(
                [
                    dict(key=k, text_value=secrets.token_hex(32))
                    for k in ["PGPASSWORD", "JWT_KEY"]
                ]
            ),
        )
    if not yc("managed-postgresql cluster get", "cactus", optional=True):
        password = payload()["PGPASSWORD"]
        yc(
            "managed-postgresql cluster create",
            "--name",
            "cactus",
            "--environment",
            "production",
            "--network-id",
            net,
            "--host",
            "zone-id=ru-central1-d,subnet-name=cactus-d,assign-public-ip=false",
            "--user",
            "name=cactus,password=" + password,
            "--database",
            "name=cactus,owner=cactus",
            "--postgresql-version",
            "16",
            "--resource-preset",
            "s3-c2-m8",
            "--disk-size",
            "20GB",
            "--disk-type",
            "network-ssd",
            "--backup-retain-period-days",
            "7",
            "--security-group-ids",
            db,
            "--async",
        )


def payload():
    return {
        x["key"]: x["text_value"]
        for x in yc("lockbox payload get", "--name", "cactus")["entries"]
    }


if __name__ == "__main__":
    base()
