import os
import tempfile
from typing import Optional

from fastapi import FastAPI, HTTPException
from faster_whisper import WhisperModel
from google.cloud import storage
from pydantic import BaseModel

app = FastAPI(title="Hospo STT", version="0.1")

MODEL_SIZE = os.getenv("STT_MODEL_SIZE", "tiny")
DEVICE = os.getenv("STT_DEVICE", "cpu")
COMPUTE_TYPE = os.getenv("STT_COMPUTE_TYPE", "int8")

_model: Optional[WhisperModel] = None


def _get_model() -> WhisperModel:
    global _model
    if _model is None:
        _model = WhisperModel(MODEL_SIZE, device=DEVICE, compute_type=COMPUTE_TYPE)
    return _model


def _parse_gs_uri(gs_uri: str) -> tuple[str, str]:
    if not gs_uri.startswith("gs://"):
        raise ValueError("gs_uri must start with gs://")
    path = gs_uri[5:]
    parts = path.split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError("gs_uri must be in the form gs://bucket/path")
    return parts[0], parts[1]


class TranscribeRequest(BaseModel):
    gs_uri: str
    language: Optional[str] = None
    task: Optional[str] = "transcribe"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/transcribe")
def transcribe(req: TranscribeRequest) -> dict[str, object]:
    try:
        bucket_name, blob_name = _parse_gs_uri(req.gs_uri)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    client = storage.Client()
    bucket = client.bucket(bucket_name)
    blob = bucket.blob(blob_name)
    if not blob.exists():
        raise HTTPException(status_code=404, detail="gs_uri not found")

    with tempfile.NamedTemporaryFile(suffix=".audio", delete=True) as tmp:
        blob.download_to_filename(tmp.name)
        model = _get_model()
        segments, info = model.transcribe(
            tmp.name,
            language=req.language,
            task=req.task or "transcribe",
        )
        text = "".join(segment.text for segment in segments).strip()

    return {
        "text": text,
        "language": getattr(info, "language", None),
        "duration": getattr(info, "duration", None),
    }
