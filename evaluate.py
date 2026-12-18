"""Evaluate the frozen classifier on labeled, plant-disjoint test photographs."""

import csv
import sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageOps
from vision import catalog, predict, stats


def evaluate(path):
    groups = {}
    labels = list(catalog)
    counts = np.zeros((len(labels), len(labels) + 1), dtype=int)
    hits = 0
    buckets = {"high": [], "low": [], "research": []}
    with path.open(encoding="utf-8-sig") as file:
        samples = list(csv.DictReader(file))
    for sample in samples:
        plant = sample["plant_id"].strip()
        split = sample["split"]
        if not plant or split not in {"train", "val", "test"}:
            raise ValueError("Invalid plant_id or split")
        if groups.setdefault(plant, split) != split:
            raise ValueError("One plant occurs in multiple splits")
        if sample["species"] not in labels:
            raise ValueError("Unsupported label")
    for sample in samples:
        if sample["split"] != "test":
            continue
        with Image.open(path.parent / sample["path"]) as raw:
            image = ImageOps.exif_transpose(raw).convert("RGB")
        expected = labels.index(sample["species"])
        scores = predict(image)
        if scores.argmax() >= len(labels) or stats(image)[2] <= 0.8:
            counts[expected, -1] += 1
            continue
        order = np.argsort(-scores[: len(labels)])
        correct = bool(expected == order[0])
        buckets["high" if scores.max() >= 0.6 else "low"].append(correct)
        if sample.get("quality") == "research":
            buckets["research"].append(correct)
        counts[expected, order[0]] += 1
        hits += int(expected in order[:3])
    total = counts.sum()
    if not total:
        raise ValueError("Empty test set")
    for group, values in buckets.items():
        print(group, sum(values), "/", len(values))
    print("abstentions", counts[:, -1].sum())
    for name, row in zip(labels, counts):
        print(name, row.tolist())
    denom = counts.sum(axis=1) + counts[:, :-1].sum(axis=0)
    active = denom > 0
    f1 = (2 * counts.diagonal()[active] / denom[active]).mean()
    print(
        f"N={total} Top-1={counts.trace() / total:.4f} Top-3={hits / total:.4f} Macro F1={f1:.4f}"
    )


if __name__ == "__main__":
    evaluate(Path(sys.argv[1]))
