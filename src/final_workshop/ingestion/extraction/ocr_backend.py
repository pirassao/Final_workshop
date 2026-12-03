"""RapidOCR CPU locale, modelli verificati e worker terminabile (step 4).

Catalogo: RapidAI/RapidOCR v3.9.2, python/rapidocr/default_models.yaml.
Nessun import del motore o accesso di rete durante check/inspect/extract-native.
"""

import hashlib
import json
import multiprocessing
from importlib.metadata import version
from pathlib import Path
from urllib.request import urlopen

from final_workshop.ingestion.config import resolve_path
from final_workshop.ingestion.inventory import hash_file
from final_workshop.reporting.artifacts import artifact_path, write_json

MODEL_SPECS = {
    "det": (
        "PP-OCRv4/det/en_PP-OCRv3_det_mobile.onnx",
        "ea07c15d38ac40cd69da3c493444ec75b44ff23840553ff8ba102c1219ed39c2",
    ),
    "rec": (
        "PP-OCRv5/rec/en_PP-OCRv5_rec_mobile.onnx",
        "c3461add59bb4323ecba96a492ab75e06dda42467c9e3d0c18db5d1d21924be8",
    ),
    "cls": (
        "PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    ),
}
MODEL_BASE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.9.2/onnx/"


class OcrExecutionError(RuntimeError):
    pass


class OcrTimeout(OcrExecutionError):
    pass


def model_manifest(root, config, *, verify=True):
    model_dir = resolve_path(root, config.ocr.model_directory)
    work = resolve_path(root, config.directories.work)
    if not model_dir.is_relative_to(work):
        raise ValueError("Directory modelli fuori da work")
    records = {}
    for role, (relative, digest) in MODEL_SPECS.items():
        path = resolve_path(root, f"{config.ocr.model_directory}/{Path(relative).name}")
        if not path.is_relative_to(model_dir):
            raise ValueError("Modello fuori dalla directory assegnata")
        if verify and (not path.is_file() or hash_file(path) != digest):
            raise ValueError(
                f"Modello OCR {role} mancante/incompatibile: "
                "eseguire documents prepare-ocr"
            )
        records[role] = {
            "name": Path(relative).name,
            "path": path.relative_to(root).as_posix(),
            "sha256": digest,
            "url": MODEL_BASE + relative,
        }
    return {
        "engine": "rapidocr",
        "engine_version": config.ocr.engine_version,
        "models": records,
    }


def prepare_models(root, config):
    manifest = model_manifest(root, config, verify=False)
    for role, item in manifest["models"].items():
        target = artifact_path(root, config.ocr.model_directory, item["name"])
        if target.is_file() and hash_file(target) == item["sha256"]:
            continue
        temporary = artifact_path(
            root, config.ocr.model_directory, item["name"] + ".partial"
        )
        try:
            # Solo questo comando esplicito può scaricare i modelli.
            with urlopen(
                item["url"], timeout=config.extractor.timeout_seconds
            ) as response:
                with temporary.open("wb") as stream:
                    while block := response.read(1024 * 1024):
                        stream.write(block)
            if hash_file(temporary) != item["sha256"]:
                raise ValueError(f"SHA-256 modello {role} non corrispondente")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    model_manifest(root, config)
    write_json(artifact_path(root, config.ocr.model_directory, "models.json"), manifest)
    return manifest


def engine_parameters(root, config, manifest):
    params = {
        "Global.text_score": 0.0,
        "Global.max_side_len": 4096,
        "Global.model_root_dir": str(resolve_path(root, config.ocr.model_directory)),
        "Det.engine_type": "onnxruntime",
        "Det.lang_type": "en",
        "Det.model_type": "mobile",
        "Det.ocr_version": "PP-OCRv4",
        "Rec.engine_type": "onnxruntime",
        "Rec.lang_type": "en",
        "Rec.model_type": "mobile",
        "Rec.ocr_version": "PP-OCRv5",
        "Cls.engine_type": "onnxruntime",
        "Cls.lang_type": "ch",
        "Cls.model_type": "mobile",
        "Cls.ocr_version": "PP-OCRv4",
        "EngineConfig.onnxruntime.use_cuda": False,
        "EngineConfig.onnxruntime.use_dml": False,
        "EngineConfig.onnxruntime.intra_op_num_threads": 2,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }
    for role, item in manifest["models"].items():
        params[f"{role.title()}.model_path"] = str(resolve_path(root, item["path"]))
    return params


def _worker(connection, params):
    # Imports confinati al processo OCR; nessun download implicito è permesso.
    import socket

    def offline(*args, **kwargs):
        raise OSError("La fase OCR è offline; usare prepare-ocr per i modelli")

    socket.socket.connect = offline
    try:
        from rapidocr import (
            EngineType,
            LangDet,
            LangRec,
            ModelType,
            OCRVersion,
            RapidOCR,
        )

        typed = dict(params)
        for name, value in params.items():
            if name.endswith(".engine_type"):
                typed[name] = EngineType(value)
            elif name.endswith(".lang_type"):
                typed[name] = (
                    LangRec(value) if name.startswith("Rec.") else LangDet(value)
                )
            elif name.endswith(".model_type"):
                typed[name] = ModelType(value)
            elif name.endswith(".ocr_version"):
                typed[name] = OCRVersion(value)
        engine = RapidOCR(params=typed)
        from omegaconf import OmegaConf

        effective = OmegaConf.to_container(engine.cfg, resolve=True, enum_to_str=True)
        connection.send({"ok": True, "ready": True, "parameters": effective})
        while True:
            png = connection.recv()
            if png is None:
                break
            result = engine(png)
            connection.send(
                {
                    "ok": True,
                    "result": {
                        "boxes": [] if result.boxes is None else result.boxes.tolist(),
                        "txts": [] if result.txts is None else list(result.txts),
                        "scores": []
                        if result.scores is None
                        else [float(s) for s in result.scores],
                        "elapse_list": []
                        if result.elapse_list is None
                        else list(result.elapse_list),
                    },
                }
            )
    except Exception as exc:
        try:
            connection.send({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        except (OSError, EOFError):
            pass
    finally:
        connection.close()


class RapidOcrBackend:
    """Un worker riusato; timeout/errori lo terminano prima del retry."""

    def __init__(self, root, config, manifest):
        if version("rapidocr") != config.ocr.engine_version:
            raise ValueError("Versione RapidOCR diversa dalla configurazione")
        self.params = engine_parameters(root, config, manifest)
        self.timeout = config.extractor.timeout_seconds
        self.runtime_version = version("onnxruntime")
        self.process = None
        self.connection = None
        self.effective_parameters = {}

    def recognize(self, png):
        if self.process is None:
            context = multiprocessing.get_context("spawn")
            self.connection, child = context.Pipe()
            self.process = context.Process(
                target=_worker, args=(child, self.params), daemon=True
            )
            self.process.start()
            child.close()
            try:
                if not self.connection.poll(self.timeout):
                    raise OcrTimeout("Timeout inizializzazione RapidOCR")
                ready = self.connection.recv()
                if not ready["ok"]:
                    raise OcrExecutionError(ready["error"])
                self.effective_parameters = ready["parameters"]
            except (OSError, EOFError, OcrExecutionError) as exc:
                self.close()
                raise OcrExecutionError(str(exc)) from exc
        try:
            self.connection.send(png)
            if not self.connection.poll(self.timeout):
                raise OcrTimeout(f"Timeout OCR dopo {self.timeout} secondi")
            response = self.connection.recv()
            if not response["ok"]:
                raise OcrExecutionError(response["error"])
            return response["result"]
        except (OSError, EOFError) as exc:
            self.close()
            raise OcrExecutionError(f"Worker OCR interrotto: {exc}") from exc
        except OcrExecutionError:
            self.close()
            raise

    def close(self):
        if self.process is not None:
            if self.process.is_alive():
                self.process.terminate()
            self.process.join(timeout=5)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(timeout=5)
            self.process.close()
            self.process = None
        if self.connection is not None:
            self.connection.close()
            self.connection = None


def content_key(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
