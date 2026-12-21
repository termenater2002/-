import numpy as np
from PIL import Image, ImageOps
import onnxruntime as rt
from functools import lru_cache


@lru_cache(maxsize=3)
def session(path):
    cfg = rt.SessionOptions()
    cfg.intra_op_num_threads = 2
    cfg.inter_op_num_threads = 1
    return rt.InferenceSession(str(path), cfg, providers=["CPUExecutionProvider"])


def normalize(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


def embed(image, path):
    im = ImageOps.fit(image, (256, 256), method=Image.Resampling.BICUBIC).crop(
        (16, 16, 240, 240)
    )
    mean, std = [0.485, 0.456, 0.406], [0.229, 0.224, 0.225]
    pixels = (np.asarray(im) / 255 - mean) / std
    out = session(path).run(
        None, {"pixel_values": pixels.transpose(2, 0, 1)[None].astype("float32")}
    )[0][0]
    return normalize(out[0])


def softmax(x):
    e = np.exp(x - x.max(axis=-1, keepdims=True))
    return e / e.sum(axis=-1, keepdims=True)
