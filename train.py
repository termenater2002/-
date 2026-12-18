import json, csv, time, hashlib
import numpy as np
from pathlib import Path
from PIL import Image, ImageOps
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, log_loss
from features import embed, normalize, softmax

labels = list(json.load(open("species.json")))
samples = list(csv.DictReader(open("observations.csv")))
assert len(set(x["sha256"] for x in samples)) == len(samples)
assert len(set(x["plant_id"] for x in samples)) == len(samples)
y = np.array([labels.index(x["species"]) for x in samples])
train, val, test = [
    np.array([x["split"] == part for x in samples]) for part in ("train", "val", "test")
]
assert all(len(set(y[m])) == len(labels) for m in (train, val, test))
print("splits", train.sum(), val.sum(), test.sum(), flush=True)
paths = {
    "clip": "model/vision_model_quantized.onnx",
    "dino": "model/dino.onnx",
}
candidates = {}


def metrics(scores, mask):
    truth = y[mask]
    order = np.argsort(-scores[mask], axis=1)
    abstain = order[:, 0] >= len(labels)
    return dict(
        top1=float((order[:, 0] == truth).mean()),
        top3=float(((order[:, :3] == truth[:, None]).any(axis=1) & ~abstain).mean()),
        macro_f1=float(
            f1_score(
                truth,
                order[:, 0],
                labels=range(len(labels)),
                average="macro",
                zero_division=0,
            )
        ),
    )


def add(name, backbone, scores, params):
    candidates[name] = (backbone, scores, params, metrics(scores, val))


speeds = {}
for backbone, path in paths.items():
    vectors = []
    times = []
    for x in samples:
        f = Path(x["path"])
        assert hashlib.sha256(f.read_bytes()).hexdigest() == x["sha256"]
        with Image.open(f) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGB")
        start = time.perf_counter()
        vectors.append(embed(im, backbone, path))
        times.append(time.perf_counter() - start)
    X = np.array(vectors)
    speeds[backbone] = np.percentile(times[1:], [50, 95]).tolist()
    print(backbone, speeds[backbone], flush=True)
    if backbone == "clip":
        raw_logits = X @ np.load("model/labels.npy").T * 100
        add("clip-zero-shot", backbone, raw_logits, None)
    centers = normalize(
        np.stack([X[train & (y == i)].mean(axis=0) for i in range(len(labels))])
    )
    add(
        backbone + "-centroid",
        backbone,
        X @ centers.T,
        dict(weights=centers, bias=np.zeros(len(labels))),
    )
    for C in (1, 10, 100):
        clf = LogisticRegression(C=C, class_weight="balanced", max_iter=1000).fit(
            X[train], y[train]
        )
        add(
            backbone + "-linear-" + str(C),
            backbone,
            clf.decision_function(X),
            dict(weights=clf.coef_, bias=clf.intercept_),
        )


def rank(k):
    b, _, _, m = candidates[k]
    return (m["macro_f1"], m["top1"], m["top3"], -speeds[b][1])


winner = max(candidates, key=rank)
backbone, scores, params, _ = candidates[winner]
print("validation winner", winner)
temperature = min(
    np.geomspace(0.01, 5, 80),
    key=lambda t: log_loss(
        y[val], softmax(scores[val] / t), labels=range(scores.shape[1])
    ),
)
report = dict(
    counts={
        k: dict(
            train=int(sum(train & (y == i))),
            val=int(sum(val & (y == i))),
            test=int(sum(test & (y == i))),
        )
        for i, k in enumerate(labels)
    },
    seconds_p50_p95=speeds,
    selected=winner,
    temperature=float(temperature),
    results={
        k: dict(validation=m, test=metrics(s, test))
        for k, (_, s, _, m) in candidates.items()
    },
)
Path("benchmark.json").write_text(json.dumps(report, indent=2))
if params:
    np.savez(
        "model/head.npz",
        backbone=backbone,
        temperature=temperature,
        classes=labels,
        **params,
    )
print(report["results"][winner])
