import json, os
import numpy as np
from features import embed, softmax
from functools import lru_cache

catalog = json.load(open("species.json"))


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


def model(kind):
    import onnxruntime as rt

    cfg = rt.SessionOptions()
    cfg.intra_op_num_threads = 2
    return rt.InferenceSession(
        "model/" + kind + "_model_quantized.onnx",
        cfg,
        providers=["CPUExecutionProvider"],
    )


def prepare():
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file("model/tokenizer.json")
    encoder = model("text")
    labels = [f"{k} cactus, {v[0]}" for k, v in catalog.items()] + [
        "an object or landscape without plants",
        "a person or animal",
        "a leafy houseplant",
        "a succulent without spines",
    ]
    embeddings = []
    for label in labels:
        vectors = []
        for prefix in ["a close up photo of ", "a photo of "]:
            ids = np.array([tokenizer.encode(prefix + label).ids], dtype=np.int64)
            vectors.append(unit(encoder.run(None, {"input_ids": ids})[0])[0])
        embeddings.append(np.mean(vectors, axis=0))
    np.save("model/labels.npy", unit(np.array(embeddings)))


@lru_cache
def head():
    with np.load("model/head.npz") as data:
        if data["classes"].tolist() != list(catalog):
            raise ValueError("Incompatible classifier labels")
        return data["weights"], data["bias"], float(data["temperature"])


def predict(im):
    weights, bias, temperature = head()
    vector = embed(im, "dino", "model/dino.onnx")
    return softmax((weights @ vector + bias) / temperature)


def stats(im):
    sample = np.asarray(im.resize((160, 160)), dtype=float)
    gray = sample.mean(axis=2)
    center = sample[32:128, 32:128]
    green = (center[:, :, 1] > center[:, :, 0] * 1.05) & (
        center[:, :, 1] > center[:, :, 2] * 1.05
    )
    return float(green.mean()), float(gray.mean()), float(np.abs(np.diff(gray)).mean())


def analyze(im, msg, previous, species):
    green, brightness, detail = stats(im)
    warnings = []
    if min(im.size) < 150 or not 30 < brightness < 231 or detail < 2:
        warnings.append("IMAGE_QUALITY_LOW")
    if msg["task_type"] == "species_recognition":
        probs = predict(im)
        choices = []
        if probs.argmax() < len(catalog) and detail > 0.8:
            for i in np.argsort(-probs[: len(catalog)])[:3]:
                name = list(catalog)[i]
                choices.append(
                    dict(
                        name=name,
                        species_id=str(species[name]),
                        confidence=float(probs[i]),
                    )
                )
        if not choices or choices[0]["confidence"] < float(
            os.getenv("THRESHOLD", ".60")
        ):
            warnings.append("LOW_CONFIDENCE")
        return dict(
            detected_species=choices[0] if choices else None,
            alternatives=choices[1:],
            warnings=warnings,
        )
    from segment import report

    observations, changes = report(im, previous, warnings)
    return dict(
        model_version="u2netp-orb-2",
        confidence=round(
            (0 if "MASK_UNCERTAIN" in warnings else 0.4 if warnings else 1)
            * min(1, detail / 12)
            * min(1, min(im.size) / 512)
            * min(1, brightness / 65, (255 - brightness) / 65),
            2,
        ),
        quality=dict(is_sufficient=not warnings, warnings=warnings),
        visual_observations=observations,
        changes=changes,
        recommendations=[
            "Повторите снимок с прежнего ракурса при рассеянном свете."
            if warnings
            else "Сохраняйте одинаковые фон, освещение и расстояние до растения."
        ],
    )


if __name__ == "__main__":
    prepare()
