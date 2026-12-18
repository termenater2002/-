"""Fetch one open-license photograph per independent observer/site."""

import json, csv, time, hashlib, concurrent.futures
from pathlib import Path
import httpx
from PIL import Image
import numpy as np

cache = Path(".dataset")
cache.mkdir(exist_ok=True)
client = httpx.Client(
    timeout=18, follow_redirects=True, headers={"User-Agent": "CactusStudy/1.0"}
)


def fetch(item):
    name, record = item
    photo = record["photos"][0]
    path = cache / (str(photo["id"]) + ".jpg")
    url = photo["url"].replace("/square.", "/medium.")
    if not url.startswith("https://inaturalist-open-data.s3.amazonaws.com/"):
        return
    try:
        if not path.exists():
            r = client.get(url)
            r.raise_for_status()
            path.write_bytes(r.content)
        im = Image.open(path)
        if min(im.size) < 180:
            return
        pixels = np.asarray(im.convert("L").resize((9, 8)))
        bits = int.from_bytes(
            np.packbits(pixels[:, 1:] > pixels[:, :-1]).tobytes(), "big"
        )
        return dict(
            species=name,
            path=str(path),
            plant_id=record["id"],
            photo_id=photo["id"],
            taxon=record["taxon"]["name"],
            quality=record["quality_grade"],
            license=photo["license_code"],
            attribution=photo["attribution"],
            url=url,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        ), bits
    except Exception:
        return


def collect():
    authors = set()
    sites = set()
    rows = []
    fingerprints = []
    for name in json.load(open("species.json")):
        src = cache / (name + "-exact.json")
        if not src.exists():
            time.sleep(1.2)
            expected = (
                "Kroenleinia grusonii" if name == "Echinocactus grusonii" else name
            )
            taxa = client.get(
                "https://api.inaturalist.org/v1/taxa", params={"q": expected}
            ).json()["results"]
            taxon = next(t["id"] for t in taxa if t["name"] == expected)
            time.sleep(1.2)
            r = client.get(
                "https://api.inaturalist.org/v1/observations",
                params=dict(
                    taxon_id=taxon,
                    photo_license="cc0,cc-by,cc-by-sa",
                    per_page=170,
                    order_by="id",
                    order="desc",
                ),
            )
            r.raise_for_status()
            src.write_bytes(r.content)
        data = json.loads(src.read_bytes())["results"]
        pool = []
        for x in sorted(data, key=lambda x: x["quality_grade"] != "research"):
            if not x.get("photos") or not x.get("taxon") or not x.get("location"):
                continue
            expected = (
                "Kroenleinia grusonii" if name == "Echinocactus grusonii" else name
            )
            if not (x["taxon"]["name"] + " ").startswith(expected + " "):
                continue
            if x["photos"][0]["license_code"] not in ["cc0", "cc-by", "cc-by-sa"]:
                continue
            author = x["user"]["id"]
            site = tuple(round(float(a), 2) for a in x["location"].split(","))
            if author in authors or site in sites:
                continue
            authors.add(author)
            sites.add(site)
            pool.append((name, x))
            if len(pool) >= 54:
                break
        accepted = []
        with concurrent.futures.ThreadPoolExecutor(5) as executor:
            for item in executor.map(fetch, pool):
                if not item:
                    continue
                row, bits = item
                if any((bits ^ old).bit_count() < 6 for old in fingerprints):
                    continue
                fingerprints.append(bits)
                accepted.append(row)
        accepted.sort(key=lambda x: x["sha256"])
        for i, row in enumerate(accepted):
            row["split"] = ["test", "val", "train", "train", "train"][i % 5]
            rows.append(row)
        print(name, len(data), len(accepted), flush=True)
        if rows:
            with open("observations.csv", "w") as f:
                writer = csv.DictWriter(f, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)


def restore():
    with open("observations.csv", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))

    def download(row):
        photo_id = str(int(row["photo_id"]))
        path = cache / (photo_id + ".jpg")
        url = row["url"]
        if str(path) != row["path"] or not url.startswith(
            f"https://inaturalist-open-data.s3.amazonaws.com/photos/{photo_id}/medium."
        ):
            raise ValueError(photo_id)
        if path.exists():
            data = path.read_bytes()
        else:
            response = client.get(url, follow_redirects=False)
            response.raise_for_status()
            data = response.content
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("SHA-256 mismatch " + photo_id)
        if not path.exists():
            path.write_bytes(data)

    with concurrent.futures.ThreadPoolExecutor(4) as executor:
        list(executor.map(download, rows))
    print("Verified", len(rows))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--collect", action="store_true", help="Replace observations.csv"
    )
    if parser.parse_args().collect:
        collect()
    else:
        restore()
