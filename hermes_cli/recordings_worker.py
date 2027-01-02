"""Batch transcription worker: ``<recordings>/incoming/`` → transcripts + RAG.

Runs as a oneshot under ``deploy/hermes-recordings-scan.service`` —
``python -I -m hermes_cli.recordings_worker`` — on the scan timer. One pass:

1. every audio file in ``incoming/`` is decoded (ffmpeg when it is not already
   a 16 kHz PCM WAV) and posted to the ``hermes-stt`` sidecar;
2. the ``transcripts/<date>/<id>.txt|.json`` sidecars are written;
3. the audio moves to ``processed/<date>/`` and the row flips ``ready`` —
   or ``failed`` when the engine *answered* with an error;
4. the transcript goes through the same ``rag.ingest`` documents path file
   uploads use (``source_kind="recording"``), as ``--as``'s principal.

Two entry points share this scan: a file dropped over syncthing/SMB gets a
fresh row (``source="folder"``), and a file the ``/api/recordings/import``
endpoint staged (``source="upload"``, row already ``processing``) is matched
by its ``audio_path`` and continued instead of duplicated.

A file the engine refuses (400-class, undecodable) is marked ``failed`` and
skipped on later scans — it stays in ``incoming/`` so an operator can see it.
A sidecar that cannot be *reached* aborts the whole pass instead: hammering a
dead engine would just mark every file failed, and the next timer run retries
files still in ``incoming`` for free.

Everything is serialized one file at a time — the box's cores are shared
with the gateway, and the unit already runs nice/idle.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from hermes_cli import recordings_db, recordings_stt

logger = logging.getLogger("recordings_worker")

AUDIO_SUFFIXES = frozenset(
    {".wav", ".wave", ".mp4", ".m4a", ".webm", ".ogg", ".opus", ".mp3",
     ".aac", ".flac"}
)

#: Decode scratch lives under the recordings dir, not /tmp — the sidecar reads
#: the path we hand it, and /opt/data is guaranteed visible to both units.
DECODE_DIRNAME = ".decode"


@dataclass
class ScanSummary:
    seen: int = 0
    transcribed: int = 0
    ingested: int = 0
    skipped: int = 0
    failed: List[str] = field(default_factory=list)


def _transcript_lines(segments: List[Dict[str, Any]]) -> str:
    lines = []
    for seg in segments:
        seconds = max(0, int(seg.get("t0_s") or 0))
        stamp = (
            f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}"
            f":{seconds % 60:02d}"
        )
        lines.append(f"[{stamp}] {seg.get('text') or ''}")
    return "\n".join(lines)


def _write_sidecars(
    root: Path, rec: Dict[str, Any], result: Dict[str, Any], date: str
) -> tuple[Path, List[Dict[str, Any]]]:
    """Persist the transcript pair; returns (txt_path, inserted_segments)."""
    out_dir = Path(root) / "transcripts" / date
    out_dir.mkdir(parents=True, exist_ok=True)
    segments = recordings_db.append_segments(
        root,
        rec["id"],
        [
            {
                "t0_s": float(seg.get("start_s") or 0.0),
                "t1_s": float(seg.get("end_s") or 0.0),
                "text": str(seg.get("text") or ""),
                "lang": seg.get("lang"),
                "emotion": seg.get("emotion"),
                "event": seg.get("event"),
            }
            for seg in result.get("segments") or []
            if str(seg.get("text") or "").strip()
        ],
    )
    txt = out_dir / f"{rec['id']}.txt"
    txt.write_text(_transcript_lines(segments) + "\n", encoding="utf-8")
    (out_dir / f"{rec['id']}.json").write_text(
        json.dumps(
            {
                "id": rec["id"],
                "title": rec["title"],
                "source": rec["source"],
                "started_at": rec["started_at"],
                "duration_s": result.get("duration_s"),
                "lang": recordings_db.dominant_lang(root, rec["id"]),
                "model": result.get("model"),
                "segments": segments,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return txt, segments


def _row_for_drop(root: Path, path: Path) -> Dict[str, Any]:
    """The row this incoming file belongs to — the import's, or a new one."""
    existing = recordings_db.find_by_audio_path(root, str(path))
    if existing is not None:
        return existing
    try:
        started = recordings_db.iso_from_timestamp(path.stat().st_mtime)
    except OSError:
        started = recordings_db.utcnow_iso()
    return recordings_db.create_recording(
        root,
        source="folder",
        status="processing",
        title=path.name,
        started_at=started,
        audio_path=str(path),
    )


def process_file(
    root: Path,
    path: Path,
    *,
    stt_url: str,
    language: str,
    keep_audio: bool = True,
    timeout: float = recordings_stt.DEFAULT_TIMEOUT_SECONDS,
    transcribe: Callable[..., Dict[str, Any]] = recordings_stt.transcribe,
    ingest: Optional[Callable[[Path], bool]] = None,
    decode: Callable[[Path, Path], Path] = recordings_stt.decode_to_wav16,
) -> Optional[Dict[str, Any]]:
    """Transcribe one drop-zone file end to end; returns the updated row.

    ``transcribe``/``decode``/``ingest`` are injectable: CI has no SenseVoice,
    no ffmpeg guarantee and no memory tier.
    """
    rec = _row_for_drop(root, path)
    if rec["status"] in ("failed", "ready"):
        logger.info(
            "skipping %s recording %s (%s)", rec["status"], rec["id"], path.name
        )
        return rec
    date = str(rec.get("started_at") or "")[:10] or recordings_db.utcnow_iso()[:10]

    decode_dir = Path(root) / DECODE_DIRNAME
    decode_dir.mkdir(parents=True, exist_ok=True)
    wav_path = decode(path, decode_dir / f"{path.name}.wav")

    result = transcribe(
        stt_url, path=wav_path, language=language, timeout=timeout
    )
    txt_path, _segments = _write_sidecars(root, rec, result, date)

    keep_path: Optional[str] = None
    if keep_audio:
        processed = Path(root) / "processed" / date
        processed.mkdir(parents=True, exist_ok=True)
        target = processed / path.name
        path.rename(target)
        keep_path = str(target)
    else:
        try:
            path.unlink()
        except OSError:
            pass

    updated = recordings_db.update_recording(
        root,
        rec["id"],
        status="ready",
        duration_s=(
            float(result["duration_s"])
            if result.get("duration_s") is not None
            else None
        ),
        lang=recordings_db.dominant_lang(root, rec["id"]),
        audio_path=keep_path,
        transcript_path=str(txt_path),
    )
    try:
        wav_path.unlink()
    except OSError:
        pass
    if ingest is not None and updated is not None:
        updated["_ingested"] = bool(ingest(txt_path))
    return updated


def scan(
    root: Path,
    *,
    stt_url: str,
    language: str = "auto",
    keep_audio: bool = True,
    timeout: float = recordings_stt.DEFAULT_TIMEOUT_SECONDS,
    transcribe: Callable[..., Dict[str, Any]] = recordings_stt.transcribe,
    ingest: Optional[Callable[[Path], bool]] = None,
    decode: Callable[[Path, Path], Path] = recordings_stt.decode_to_wav16,
) -> ScanSummary:
    """One pass over ``incoming/``. Raises only for engine-unreachable."""
    summary = ScanSummary()
    incoming = Path(root) / "incoming"
    if not incoming.is_dir():
        return summary
    for path in sorted(p for p in incoming.iterdir() if p.is_file()):
        if path.suffix.lower() not in AUDIO_SUFFIXES:
            summary.skipped += 1
            continue
        summary.seen += 1
        try:
            rec = process_file(
                root,
                path,
                stt_url=stt_url,
                language=language,
                keep_audio=keep_audio,
                timeout=timeout,
                transcribe=transcribe,
                ingest=ingest,
                decode=decode,
            )
        except recordings_stt.SttUnavailableError:
            raise  # transient — the next timer run retries; abort the pass
        except Exception as exc:  # noqa: BLE001 - per-file failure, not a run failure
            rec = recordings_db.find_by_audio_path(root, str(path))
            if rec is not None:
                recordings_db.update_recording(root, rec["id"], status="failed")
            summary.failed.append(f"{path.name}: {exc}")
            logger.warning("recordings scan: %s failed (%s)", path.name, exc)
            continue
        if rec is not None and rec["status"] == "ready":
            summary.transcribed += 1
            if rec.pop("_ingested", False):
                summary.ingested += 1
        elif rec is not None:
            summary.skipped += 1
    return summary


# ---------------------------------------------------------------------------
# RAG ingest — the same path as uploads (rag.ingest), resolved once per run
# ---------------------------------------------------------------------------


def _make_ingest(acting_as: str, mode: Optional[str] = None):
    """Build the ``ingest(txt_path) -> bool`` callback, or ``None`` if unwired.

    Resolves the principal lazily at scan time so a box with no memory tier
    (or no enrolled principal) still gets transcripts on disk — same trade-off
    the API's finalize makes. The callback returns False when it skipped, so
    the scan summary counts real ingests, not attempts.
    """

    def ingest(txt_path: Path) -> bool:
        from hermes_cli.access import PrincipalStore
        from hermes_cli.config import load_config
        from hermes_cli.datastore import get_store
        from plugins.memory.supabase_pgvector.rag import RagStore
        from plugins.memory.supabase_pgvector.store import PgvectorMemoryStore

        config = load_config()
        app_store = (
            get_store("supabase-app", mode) if mode else get_store("supabase-app")
        )
        principals = PrincipalStore(app_store)
        rag = RagStore(PgvectorMemoryStore(app_store, config=config))
        text = Path(txt_path).read_text(encoding="utf-8")

        async def _run() -> bool:
            principal = (
                await principals.get(acting_as)
                if acting_as
                else await principals.get_owner()
            )
            if principal is None:
                logger.warning(
                    "recordings scan: no principal %r — ingest skipped",
                    acting_as or "(owner)",
                )
                return False
            await rag.initialize()
            await rag.ingest(
                principal,
                source_kind="recording",
                source_ref=Path(txt_path).stem,
                title=Path(txt_path).stem,
                text=text,
            )
            return True

        return asyncio.run(_run())

    return ingest


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="recordings_worker",
        description="Scan the recordings drop zone; transcribe + ingest.",
    )
    parser.add_argument(
        "--as",
        dest="acting_as",
        default="",
        help="Principal to file ingested transcripts under (default: owner)",
    )
    parser.add_argument("--dir", default=None, help="Override recordings.dir")
    parser.add_argument("--mode", default=None, help="Datastore mode override")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    settings = recordings_db.settings()
    root = Path(args.dir).expanduser() if args.dir else Path(settings["dir"])
    if not settings["enabled"]:
        logger.info("recordings are disabled in config; nothing to do")
        return 0
    recordings_db.ensure_layout(root)

    ingest = _make_ingest(args.acting_as, args.mode)
    summary = scan(
        root,
        stt_url=settings["stt_url"],
        language=settings["language"],
        keep_audio=settings["keep_audio"],
        timeout=settings["stt_timeout_seconds"],
        ingest=ingest,
    )
    logger.info(
        "scan done: seen=%d transcribed=%d ingested=%d skipped=%d failed=%d",
        summary.seen,
        summary.transcribed,
        summary.ingested,
        summary.skipped,
        len(summary.failed),
    )
    return 1 if summary.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
