"""HTTP routes for the recordings archive — the web half of PR 2.

Implements the frozen contract in
``plans/2027-01-02-audio-archive-pipeline.md`` so the agent-home BFF (PR 3)
has a stable shape to forward:

* ``POST   /api/recordings``                    start a live session
* ``POST   /api/recordings/{id}/segments``      one audio chunk → new segments
* ``POST   /api/recordings/{id}/finalize``      write transcripts + RAG ingest
* ``POST   /api/recordings/{id}/abort``         discard an open session
* ``GET    /api/recordings``                    list with filters
* ``GET    /api/recordings/{id}``               detail incl. segments
* ``GET    /api/recordings/{id}/audio``         stored audio
* ``PATCH  /api/recordings/{id}``               title / starred
* ``DELETE /api/recordings/{id}``               row + files
* ``POST   /api/recordings/import``             manual upload → worker queue

Auth is the app-wide gate — nothing here is added to ``public_paths``, so
``gated_auth_middleware`` (the ``hermes_session_at`` cookie) covers every
route exactly like ``/api/audio/transcribe``.

Live sessions buffer decoded PCM under ``<dir>/live/<id>.pcm``; finalize
wraps it as ``processed/<date>/<id>.wav`` and writes the
``transcripts/<date>/<id>.txt|.json`` sidecars before enqueueing the same
``rag.ingest`` path file uploads use (``source_kind="recording"``). All
blocking work — sqlite, ffmpeg, the sidecar call — runs off the event loop
via ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import threading
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from hermes_cli import recordings_db, recordings_stt

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/recordings")

#: One chunk is one VAD pause (seconds of audio); this bound exists for the
#: pathological client, not the honest one.
MAX_CHUNK_BYTES = 25 * 1024 * 1024
_MAX_IMPORT_BYTES = 512 * 1024 * 1024
_MAX_LIST_LIMIT = 200

#: mime → file suffix for segment bodies and imports. The contract names
#: wav/mp4/webm/m4a; the rest are the common containers ffmpeg reads.
_MIME_SUFFIXES: Dict[str, str] = {
    "audio/wav": ".wav",
    "audio/wave": ".wav",
    "audio/x-wav": ".wav",
    "audio/mp4": ".mp4",
    "audio/m4a": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/webm": ".webm",
    "video/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/mpeg": ".mp3",
    "audio/aac": ".aac",
    "audio/flac": ".flac",
}

#: Suffixes accepted for folder drops and imports (mirrors the mime table).
AUDIO_SUFFIXES = frozenset(
    {".wav", ".wave", ".mp4", ".m4a", ".webm", ".ogg", ".opus", ".mp3",
     ".aac", ".flac"}
)

_PCM_BYTES_PER_SECOND = recordings_stt.TARGET_SAMPLE_RATE * 2

# Serializes "measure buffered pcm → append → insert segment rows" so two
# chunk POSTs for the same session can't interleave offsets. Decode and the
# stt call stay outside the lock.
_APPEND_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Settings / storage helpers
# ---------------------------------------------------------------------------


def _settings() -> Dict[str, Any]:
    return recordings_db.settings()


def _root() -> Path:
    return recordings_db.recordings_dir()


def _require_enabled() -> None:
    if not _settings()["enabled"]:
        raise HTTPException(status_code=404, detail="Recordings are disabled")


def _live_pcm_path(root: Path, recording_id: str) -> Path:
    return Path(root) / "live" / f"{recording_id}.pcm"


def _get_or_404(root: Path, recording_id: str) -> Dict[str, Any]:
    rec = recordings_db.get_recording(root, recording_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="No such recording")
    return rec


def _require_session(rec: Dict[str, Any]) -> None:
    """The session-scoped routes 404 on a non-recording row (contract)."""
    if rec["status"] != "recording":
        raise HTTPException(status_code=404, detail="Session is not recording")


def _public(rec: Dict[str, Any]) -> Dict[str, Any]:
    """The row as the contract returns it (no file paths leak)."""
    out = {
        key: rec[key]
        for key in (
            "id", "title", "source", "status", "started_at", "duration_s",
            "lang", "starred", "created_at", "updated_at",
        )
    }
    return out


def _summary(rec: Dict[str, Any]) -> Dict[str, Any]:
    """The list-item shape: row + segment_count + emotions."""
    out = _public(rec)
    out["segment_count"] = rec.get("segment_count", 0)
    out["emotions"] = rec.get("emotions", [])
    return out


def _detail(root: Path, rec: Dict[str, Any]) -> Dict[str, Any]:
    out = _public(rec)
    out["language_hint"] = rec["language_hint"]
    out["audio_url"] = (
        f"/api/recordings/{rec['id']}/audio" if rec.get("audio_path") else None
    )
    out["segments"] = recordings_db.segments_for(root, rec["id"])
    return out


def _date_for(rec: Dict[str, Any]) -> str:
    """YYYY-MM-DD bucket — the session's day, not the day it was finalized."""
    return str(rec.get("started_at") or "")[:10] or recordings_db.utcnow_iso()[:10]


def _write_pcm_wav(pcm_path: Path, dst: Path) -> Optional[Path]:
    """Wrap buffered s16le as a playable WAV; None when there is no audio."""
    if not pcm_path.exists() or pcm_path.stat().st_size == 0:
        return None
    dst.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dst), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(recordings_stt.TARGET_SAMPLE_RATE)
        handle.writeframes(pcm_path.read_bytes())
    return dst


def _transcript_text(segments: List[Dict[str, Any]]) -> str:
    """Timestamped lines — human-readable, and what RAG chunks embed."""
    lines = []
    for seg in segments:
        seconds = max(0, int(seg["t0_s"]))
        stamp = f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"
        lines.append(f"[{stamp}] {seg['text']}")
    return "\n".join(lines)


def _write_transcripts(
    root: Path, rec: Dict[str, Any], segments: List[Dict[str, Any]]
) -> Path:
    """The ``<id>.txt`` + ``<id>.json`` sidecars under transcripts/<date>/."""
    import json

    date = _date_for(rec)
    out_dir = Path(root) / "transcripts" / date
    out_dir.mkdir(parents=True, exist_ok=True)
    txt_path = out_dir / f"{rec['id']}.txt"
    txt_path.write_text(_transcript_text(segments) + "\n", encoding="utf-8")
    (out_dir / f"{rec['id']}.json").write_text(
        json.dumps(
            {
                "id": rec["id"],
                "title": rec["title"],
                "source": rec["source"],
                "started_at": rec["started_at"],
                "duration_s": rec["duration_s"],
                "lang": rec["lang"],
                "language_hint": rec["language_hint"],
                "segments": segments,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return txt_path


async def _ingest_transcript(
    request: Request, rec: Dict[str, Any], text: str
) -> None:
    """Enqueue the same documents/RAG ingest file uploads use — best-effort.

    A box without the memory tier (no principal store, no Supabase) still
    gets a finalized recording; the transcript files stay on disk for a later
    ``ingest-files`` pass. Tests stub this symbol rather than standing up
    Postgres.
    """
    if not text.strip():
        return
    try:
        from hermes_cli.web_server import _comms_resolve_principal

        principal = await _comms_resolve_principal(request, allow_as=False)
        from hermes_cli.config import load_config
        from hermes_cli.datastore import get_store
        from plugins.memory.supabase_pgvector.rag import RagStore
        from plugins.memory.supabase_pgvector.store import PgvectorMemoryStore

        rag = RagStore(
            PgvectorMemoryStore(get_store("supabase-app"), config=load_config())
        )
        await rag.initialize()
        await rag.ingest(
            principal,
            source_kind="recording",
            source_ref=str(rec["id"]),
            title=rec["title"] or f"recording {rec['id']}",
            text=text,
        )
    except Exception as exc:  # noqa: BLE001 - ingest must not fail finalize
        logger.warning(
            "recordings: transcript ingest for %s skipped (%s)", rec["id"], exc
        )


# ---------------------------------------------------------------------------
# Request/response models
# ---------------------------------------------------------------------------


class StartRecordingRequest(BaseModel):
    source: str = "widget"
    language_hint: Optional[str] = None
    title: Optional[str] = None


class FinalizeRequest(BaseModel):
    duration_s: Optional[float] = None
    title: Optional[str] = None


class PatchRecordingRequest(BaseModel):
    title: Optional[str] = None
    starred: Optional[bool] = None


# ---------------------------------------------------------------------------
# Live capture lifecycle
# ---------------------------------------------------------------------------


@router.post("", status_code=201)
async def start_recording(payload: StartRecordingRequest) -> Dict[str, Any]:
    _require_enabled()
    source = (payload.source or "widget").strip().lower()
    if source not in recordings_db.SOURCES:
        raise HTTPException(
            status_code=400,
            detail=f"source must be one of {', '.join(recordings_db.SOURCES)}",
        )
    hint = (payload.language_hint or "").strip().lower() or None
    if hint is not None and hint not in recordings_db.LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"language_hint must be one of "
            f"{', '.join(recordings_db.LANGUAGES)}",
        )
    settings = _settings()
    root = _root()
    rec = await asyncio.to_thread(
        lambda: _create(root, source, hint, payload.title)
    )
    return {
        "id": rec["id"],
        "status": rec["status"],
        "started_at": rec["started_at"],
        "language_hint": rec["language_hint"] or settings["language"],
    }


def _create(
    root: Path, source: str, hint: Optional[str], title: Optional[str]
) -> Dict[str, Any]:
    recordings_db.ensure_layout(root)
    return recordings_db.create_recording(
        root, source=source, language_hint=hint, title=(title or "").strip() or None,
    )


async def _read_chunk(request: Request) -> tuple[bytes, str, Optional[float]]:
    """Normalize the two segment body shapes into (bytes, mime, client_t0).

    ``multipart/form-data`` with an ``audio`` file field, or JSON
    ``{"audio": "<base64>", "mime_type": ..., "client_t0_s": ...}``.
    """
    content_type = request.headers.get("content-type", "")
    client_t0: Optional[float] = None
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("audio")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(
                status_code=400, detail="multipart field 'audio' is required"
            )
        data = await upload.read()
        mime = getattr(upload, "content_type", "") or ""
        raw_t0 = form.get("client_t0_s")
        if raw_t0 is not None and str(raw_t0).strip():
            try:
                client_t0 = float(raw_t0)
            except (TypeError, ValueError):
                raise HTTPException(
                    status_code=400, detail="client_t0_s must be a number"
                )
    else:
        try:
            body = await request.json()
        except Exception as exc:  # noqa: BLE001 - any bad body is a 400
            raise HTTPException(
                status_code=400,
                detail="body must be JSON or multipart/form-data",
            ) from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="body must be an object")
        encoded = body.get("audio")
        if not isinstance(encoded, str) or not encoded:
            raise HTTPException(
                status_code=400, detail="missing field: audio (base64)"
            )
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(
                status_code=400, detail="audio is not valid base64"
            ) from exc
        mime = str(body.get("mime_type") or "")
        raw_t0 = body.get("client_t0_s")
        if raw_t0 is not None:
            try:
                client_t0 = float(raw_t0)
            except (TypeError, ValueError):
                raise HTTPException(
                    status_code=400, detail="client_t0_s must be a number"
                )
    if not data:
        raise HTTPException(status_code=400, detail="audio chunk is empty")
    if len(data) > MAX_CHUNK_BYTES:
        raise HTTPException(status_code=413, detail="audio chunk is too large")
    normalized = mime.split(";", 1)[0].strip().lower()
    if normalized not in _MIME_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail=f"mime_type must be one of {', '.join(sorted(_MIME_SUFFIXES))}",
        )
    return data, normalized, client_t0


def _decode_chunk(
    root: Path, recording_id: str, data: bytes, mime: str
) -> bytes:
    """Chunk bytes → s16le 16 kHz mono WAV bytes for the engine + the buffer."""
    import secrets as _secrets

    live = Path(root) / "live"
    live.mkdir(parents=True, exist_ok=True)
    tag = _secrets.token_hex(4)
    src = live / f"{recording_id}.{tag}.src"
    wav = live / f"{recording_id}.{tag}.wav"
    try:
        # decode_to_wav16 short-circuits a WAV already at 16 kHz mono s16le
        # (no ffmpeg needed); anything else — including a WAV at another
        # rate/channel count — goes through ffmpeg so the buffered PCM the
        # t0 offsets are measured against is uniform.
        src.write_bytes(data)
        recordings_stt.decode_to_wav16(src, wav)
        return wav.read_bytes()
    finally:
        for path in (src, wav):
            try:
                path.unlink()
            except OSError:
                pass


def _pcm_from_wav(wav_bytes: bytes) -> bytes:
    """The sample frames of a WAV we produced (always 16 kHz mono s16le)."""
    import io

    with wave.open(io.BytesIO(wav_bytes), "rb") as handle:
        return handle.readframes(handle.getnframes())


@router.post("/{recording_id}/segments")
async def append_segment(request: Request, recording_id: str) -> Dict[str, Any]:
    _require_enabled()
    root = _root()
    rec = _get_or_404(root, recording_id)
    _require_session(rec)

    data, mime, client_t0 = await _read_chunk(request)
    settings = _settings()
    language = rec["language_hint"] or settings["language"]

    try:
        wav_bytes = await asyncio.to_thread(
            _decode_chunk, root, recording_id, data, mime
        )
    except recordings_stt.AudioDecodeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    pcm = await asyncio.to_thread(_pcm_from_wav, wav_bytes)

    try:
        result = await asyncio.to_thread(
            recordings_stt.transcribe,
            settings["stt_url"],
            data=wav_bytes,
            language=language,
            timeout=min(settings["stt_timeout_seconds"], 600.0),
        )
    except recordings_stt.SttUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except recordings_stt.SttError as exc:
        status = exc.status if exc.status and exc.status < 500 else 502
        raise HTTPException(status_code=status, detail=str(exc)) from exc

    pcm_path = _live_pcm_path(root, recording_id)

    def _append() -> List[Dict[str, Any]]:
        with _APPEND_LOCK:
            buffered = pcm_path.stat().st_size if pcm_path.exists() else 0
            base_s = (
                client_t0
                if client_t0 is not None
                else buffered / _PCM_BYTES_PER_SECOND
            )
            pcm_path.parent.mkdir(parents=True, exist_ok=True)
            with pcm_path.open("ab") as handle:
                handle.write(pcm)
            rows = [
                {
                    "t0_s": base_s + float(seg.get("start_s") or 0.0),
                    "t1_s": base_s + float(seg.get("end_s") or 0.0),
                    "text": str(seg.get("text") or ""),
                    "lang": seg.get("lang"),
                    "emotion": seg.get("emotion"),
                    "event": seg.get("event"),
                }
                for seg in result.get("segments") or []
                if str(seg.get("text") or "").strip()
            ]
            return recordings_db.append_segments(root, recording_id, rows)

    inserted = await asyncio.to_thread(_append)
    return {"segments": inserted}


@router.post("/{recording_id}/finalize")
async def finalize_recording(
    request: Request, recording_id: str, payload: Optional[FinalizeRequest] = None
) -> Dict[str, Any]:
    _require_enabled()
    root = _root()
    rec = _get_or_404(root, recording_id)
    if rec["status"] == "ready":
        # Idempotent retry — a flaky client gets the same answer twice.
        return _finalize_payload(root, rec)
    _require_session(rec)

    settings = _settings()
    pcm_path = _live_pcm_path(root, recording_id)

    def _finalize() -> Dict[str, Any]:
        date = _date_for(rec)
        audio_path: Optional[str] = None
        if settings["keep_audio"]:
            wav = _write_pcm_wav(
                pcm_path, Path(root) / "processed" / date / f"{recording_id}.wav"
            )
            audio_path = str(wav) if wav is not None else None
        segments = recordings_db.segments_for(root, recording_id)
        duration_s = (
            float(payload.duration_s)
            if payload and payload.duration_s is not None
            else (
                max((float(s["t1_s"]) for s in segments), default=0.0)
                or (
                    pcm_path.stat().st_size / _PCM_BYTES_PER_SECOND
                    if pcm_path.exists()
                    else 0.0
                )
            )
        )
        updated = recordings_db.update_recording(
            root,
            recording_id,
            status="ready",
            duration_s=duration_s,
            lang=recordings_db.dominant_lang(root, recording_id),
            audio_path=audio_path,
            **(
                {"title": payload.title.strip() or rec["title"]}
                if payload and payload.title and payload.title.strip()
                else {}
            ),
        )
        assert updated is not None
        transcript_path = _write_transcripts(root, updated, segments)
        updated = recordings_db.update_recording(
            root, recording_id, transcript_path=str(transcript_path)
        )
        assert updated is not None
        try:
            pcm_path.unlink()
        except OSError:
            pass
        return updated

    rec = await asyncio.to_thread(_finalize)
    text = _transcript_text(recordings_db.segments_for(root, recording_id))
    await _ingest_transcript(request, rec, text)
    return _finalize_payload(root, rec)


def _finalize_payload(root: Path, rec: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": rec["id"],
        "status": rec["status"],
        "duration_s": rec["duration_s"],
        "segment_count": len(recordings_db.segments_for(root, rec["id"])),
    }


@router.post("/{recording_id}/abort", status_code=204)
async def abort_recording(recording_id: str) -> None:
    _require_enabled()
    root = _root()
    rec = _get_or_404(root, recording_id)
    _require_session(rec)

    def _abort() -> None:
        recordings_db.delete_recording(root, recording_id)
        try:
            _live_pcm_path(root, recording_id).unlink()
        except OSError:
            pass

    await asyncio.to_thread(_abort)
    return None


# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------


def _date_param(value: Optional[str], *, field: str) -> Optional[str]:
    if not value or not str(value).strip():
        return None
    raw = str(value).strip()
    if len(raw) != 10 or raw[4] != "-" or raw[7] != "-":
        raise HTTPException(
            status_code=400, detail=f"{field} must be a YYYY-MM-DD date"
        )
    return raw


@router.get("")
async def list_recordings(
    from_: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = None,
    lang: Optional[str] = None,
    source: Optional[str] = None,
    q: Optional[str] = None,
    starred: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> Dict[str, Any]:
    _require_enabled()
    root = _root()
    if not recordings_db.db_path(root).exists():
        return {"recordings": [], "total": 0}
    starred_flag = (
        str(starred).strip().lower() in ("1", "true", "yes")
        if starred is not None
        else None
    )
    rows, total = await asyncio.to_thread(
        lambda: recordings_db.list_recordings(
            root,
            date_from=_date_param(from_, field="from"),
            date_to=_date_param(to, field="to"),
            lang=(lang or "").strip() or None,
            source=(source or "").strip() or None,
            query=(q or "").strip() or None,
            starred=starred_flag,
            limit=max(1, min(int(limit or 50), _MAX_LIST_LIMIT)),
            offset=max(0, int(offset or 0)),
        )
    )
    return {"recordings": [_summary(row) for row in rows], "total": total}


@router.get("/{recording_id}")
async def get_recording(recording_id: str) -> Dict[str, Any]:
    _require_enabled()
    root = _root()
    rec = _get_or_404(root, recording_id)
    return await asyncio.to_thread(_detail, root, rec)


@router.get("/{recording_id}/audio")
async def get_audio(recording_id: str) -> FileResponse:
    _require_enabled()
    root = _root()
    rec = _get_or_404(root, recording_id)
    audio_path = rec.get("audio_path")
    if not audio_path:
        raise HTTPException(status_code=404, detail="No audio stored")
    path = Path(audio_path)
    try:
        path.resolve().relative_to(Path(root).resolve())
    except ValueError:
        raise HTTPException(status_code=404, detail="No audio stored") from None
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No audio stored")
    return FileResponse(str(path), media_type="audio/wav", filename=path.name)


@router.patch("/{recording_id}")
async def patch_recording(
    recording_id: str, payload: PatchRecordingRequest
) -> Dict[str, Any]:
    _require_enabled()
    root = _root()
    _get_or_404(root, recording_id)
    fields: Dict[str, Any] = {}
    if payload.title is not None:
        fields["title"] = payload.title.strip() or None
    if payload.starred is not None:
        fields["starred"] = bool(payload.starred)
    if not fields:
        raise HTTPException(status_code=400, detail="nothing to update")
    updated = await asyncio.to_thread(
        lambda: recordings_db.update_recording(root, recording_id, **fields)
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="No such recording")
    return _public(updated)


@router.delete("/{recording_id}", status_code=204)
async def delete_recording(recording_id: str) -> None:
    _require_enabled()
    root = _root()
    _get_or_404(root, recording_id)

    def _delete() -> None:
        rec = recordings_db.delete_recording(root, recording_id)
        if rec is None:
            return
        candidates = [rec.get("audio_path"), rec.get("transcript_path")]
        if rec.get("transcript_path"):
            candidates.append(
                str(Path(rec["transcript_path"]).with_suffix(".json"))
            )
        candidates.append(str(_live_pcm_path(root, recording_id)))
        for raw in candidates:
            if not raw:
                continue
            try:
                Path(raw).unlink()
            except OSError:
                pass

    await asyncio.to_thread(_delete)
    return None


# ---------------------------------------------------------------------------
# Import (manual upload → the batch worker's drop zone)
# ---------------------------------------------------------------------------


@router.post("/import", status_code=201)
async def import_recording(request: Request) -> Dict[str, Any]:
    """Drop an uploaded file into ``incoming/``; the worker does the rest.

    Returns immediately with ``status="processing"`` — the client polls
    ``GET /api/recordings/{id}`` until the scan flips it to ``ready``.
    """
    _require_enabled()
    content_type = request.headers.get("content-type", "")
    if not content_type.startswith("multipart/form-data"):
        raise HTTPException(
            status_code=400, detail="import expects multipart/form-data"
        )
    form = await request.form()
    upload = form.get("file") or form.get("audio")
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(
            status_code=400, detail="multipart file field is required"
        )
    filename = Path(str(getattr(upload, "filename", "") or "")).name
    mime = str(getattr(upload, "content_type", "") or "")
    suffix = Path(filename).suffix.lower()
    normalized = mime.split(";", 1)[0].strip().lower()
    if suffix not in AUDIO_SUFFIXES:
        suffix = _MIME_SUFFIXES.get(normalized, "")
    if not suffix:
        raise HTTPException(
            status_code=400,
            detail="unsupported audio type — expected one of "
            + ", ".join(sorted(AUDIO_SUFFIXES)),
        )
    data = await upload.read()
    if not data:
        raise HTTPException(status_code=400, detail="uploaded file is empty")
    if len(data) > _MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="file is too large")

    root = _root()
    title = (form.get("title") or filename or "").strip() or None
    rec = await asyncio.to_thread(
        lambda: _store_import(root, filename, suffix, title, data)
    )
    return {"id": rec["id"], "status": rec["status"]}


def _store_import(
    root: Path, filename: str, suffix: str, title: Optional[str], data: bytes
) -> Dict[str, Any]:
    recordings_db.ensure_layout(root)
    rec = recordings_db.create_recording(
        root,
        source="upload",
        status="processing",
        title=title,
    )
    target = Path(root) / "incoming" / f"{rec['id']}{suffix}"
    target.write_bytes(data)
    updated = recordings_db.update_recording(
        root, rec["id"], audio_path=str(target)
    )
    return updated or rec
