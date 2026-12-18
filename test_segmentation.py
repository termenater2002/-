"""Measure stability on held-out photos using controlled in-memory perturbations."""

import csv, json
from PIL import Image, ImageOps
import numpy as np
from pathlib import Path
import cv2
from segment import measure, compare


def test_stability():
    rows = [r for r in csv.DictReader(open("observations.csv")) if r["split"] == "test"]
    deltas = {key: [] for key in ["same", "exposure", "angle", "outside_mask"]}
    for row in rows:
        with Image.open(row["path"]) as raw:
            image = ImageOps.exif_transpose(raw).convert("RGB")
        initial = measure(image)
        if initial is None:
            continue
        rgb = np.array(image)
        h, w = rgb.shape[:2]
        outside = cv2.resize(
            initial[1].astype("uint8"), (w, h), interpolation=cv2.INTER_NEAREST
        )
        replaced = rgb.copy()
        replaced[cv2.dilate(outside, np.ones((25, 25), np.uint8)) == 0] = [
            130,
            170,
            200,
        ]
        tilt = cv2.getRotationMatrix2D((w / 2, h / 2), 8, 0.94)
        for key, pixels in [
            ("same", rgb),
            ("exposure", (rgb * 0.78).astype("uint8")),
            ("angle", cv2.warpAffine(rgb, tilt, (w, h), borderMode=cv2.BORDER_REFLECT)),
            ("outside_mask", replaced),
        ]:
            d = compare(initial, measure(Image.fromarray(pixels)))
            if d is not None:
                deltas[key].append(abs(d) * 100)
    results = {
        key: dict(
            total=len(rows),
            matched=len(values),
            median_pp=float(np.median(values)),
            p95_pp=float(np.percentile(values, 95)),
        )
        for key, values in deltas.items()
    }
    print(results)
    Path("segmentation-results.json").write_text(json.dumps(results, indent=2))
    assert max(deltas["same"]) < 0.01
    assert measure(Image.new("RGB", (320, 320), "black")) is None


if __name__ == "__main__":
    test_stability()
