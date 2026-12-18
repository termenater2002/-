from pathlib import Path
import zipfile, re

files = [
    Path(n)
    for n in """README.md OPERATIONS.md .env.example demo/cactus.jpg Dockerfile .dockerignore .gitignore compose.yaml gateway.yaml schema.sql index.html species.json requirements.txt requirements-dev.txt
api.py common.py worker.py vision.py evaluate.py agent.py monitor.py dashboard.py infra.py services.py telemetry_setup.py machine.py release.py observe.py status.py verify_cloud.py bootstrap.sh prepare.sh restore-check.sh test_browser.py test_flow.py test_load.py
ML.md ACCEPTANCE.md alerts.json features.py segment.py faults.py faults.sh test_segmentation.py soak.py dataset.py train.py observations.csv benchmark.json evaluation.txt segmentation-results.json load-results.json pack.py
docs/architecture.svg docs/cloud/compute.png docs/cloud/database.png docs/cloud/queues.png docs/cloud/storage.png
demo_run.py demo/index.html demo/sources.csv demo/input/01.jpg demo/input/02.jpg demo/input/03.jpg demo/input/04.jpg demo/input/05.jpg
demo/result/run.log demo/result/worker.log demo/result/cactus.gif demo/result/cactus.mp4
model/LICENSE-DINO model/LICENSE-U2NET model/dino.onnx model/u2netp.onnx model/head.npz
model/LICENSE model/tokenizer.json model/vision_model_quantized.onnx model/text_model_quantized.onnx model/labels.npy""".split()
]
with zipfile.ZipFile(
    "plant-helper.tmp.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=5
) as z:
    for f in files:
        if f.suffix not in [".onnx", ".npy", ".npz", ".jpg", ".gif", ".mp4", ".png"]:
            assert not re.search(
                r"X-Amz-Signature=[a-f0-9]+|BEGIN (OPENSSH |RSA )?PRIVATE KEY|AQVN[a-zA-Z0-9_-]{25,}|y0_[a-zA-Z0-9_-]{30,}",
                f.read_text(),
            )
        z.write(f, "plant-helper/" + str(f))
with zipfile.ZipFile("plant-helper.tmp.zip") as z:
    assert not z.testzip()
    for f in files:
        assert z.read("plant-helper/" + str(f)) == f.read_bytes()
    Path("plant-helper.tmp.zip").replace("plant-helper.zip")
    print(
        "Archive verified",
        len(z.namelist()),
        "files",
        Path("plant-helper.zip").stat().st_size,
    )
