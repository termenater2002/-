"""Foreground measurements and robust registration of repeated observations."""

import cv2
import numpy as np
from features import session

cv2.setNumThreads(1)


def measure(im):
    sample = im.copy()
    sample.thumbnail((640, 640))
    rgb = np.asarray(sample)
    resized = cv2.resize(rgb, (320, 320), interpolation=cv2.INTER_AREA).astype(
        np.float32
    )
    resized /= max(1.0, resized.max())
    resized = (resized - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    net = session("model/u2netp.onnx")
    mask = net.run(
        [net.get_outputs()[0].name],
        {net.get_inputs()[0].name: resized.transpose(2, 0, 1)[None].astype("float32")},
    )[0].squeeze()
    mask = cv2.resize(mask, sample.size)
    binary = np.uint8(mask > 0.55)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(binary)
    if count <= 1:
        return None
    component = 1 + stats[1:, cv2.CC_STAT_AREA].argmax()
    core = cv2.erode(np.uint8(labels == component), np.ones((5, 5), np.uint8))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    valid = (core > 0) & (gray > 20) & (gray < 238)
    if valid.mean() < 0.025 or core.mean() > 0.96 or min(rgb.shape[:2]) < 100:
        return None
    # Chromaticity cancels a common exposure multiplier across RGB.
    normalized = rgb.astype(float) / np.maximum(rgb.sum(axis=2, keepdims=True), 1)
    excess = normalized[:, :, 1] - np.maximum(normalized[:, :, 0], normalized[:, :, 2])
    return gray, valid, excess


def compare(a, b):
    if a is None or b is None:
        return None
    orb = cv2.ORB_create(nfeatures=1200)
    descriptors = [
        orb.detectAndCompute(gray, np.uint8(mask) * 255) for gray, mask, _ in (a, b)
    ]
    (ka, da), (kb, db) = descriptors
    if da is None or db is None or min(len(da), len(db)) < 10:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(db, da, k=2)
    good = [m for m, n in pairs if m.distance < 0.74 * n.distance]
    if len(good) < 10:
        return None
    source = np.float32([kb[m.queryIdx].pt for m in good])
    target = np.float32([ka[m.trainIdx].pt for m in good])
    matrix, inliers = cv2.estimateAffinePartial2D(
        source, target, method=cv2.RANSAC, ransacReprojThreshold=3
    )
    if matrix is None or inliers.sum() < 8 or inliers.mean() < 0.45:
        return None
    shape = a[0].shape[::-1]
    aligned = (
        cv2.warpAffine(b[1].astype("uint8"), matrix, shape, flags=cv2.INTER_NEAREST) > 0
    )
    common = aligned & a[1]
    if common.sum() < 0.5 * max(aligned.sum(), a[1].sum()):
        return None
    previous = cv2.warpAffine(b[2], matrix, shape)
    return float((a[2][common] > 0.025).mean() - (previous[common] > 0.025).mean())


def report(im, previous, warnings):
    current = measure(im)
    observations = []
    if current is None:
        warnings.append("MASK_UNCERTAIN")
        observations.append(
            dict(
                feature="mask",
                description="Не удалось уверенно выделить растение. Снимите его целиком на однотонном фоне.",
            )
        )
    else:
        _, valid, color = current
        observations.append(
            dict(
                feature="color",
                description=f"В выделенной области зелёные оттенки преобладают на {(color[valid] > 0.025).mean():.1%} пригодных для сравнения пикселей.",
            )
        )
    changes = []
    for i, photo in enumerate(previous, 1):
        diff = compare(current, measure(photo))
        if diff is None:
            changes.append(
                f"Снимок №{i}: недостаточно совпадающих деталей для сравнения."
            )
            if "ALIGNMENT_UNCERTAIN" not in warnings:
                warnings.append("ALIGNMENT_UNCERTAIN")
        else:
            changes.append(
                f"Снимок №{i}: доля зелёных оттенков в совпадающей области изменилась на {100 * diff:+.1f} п.п."
            )
    return observations, changes
