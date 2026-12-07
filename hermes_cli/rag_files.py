"""Ingest local text documents into layer 4 (``hermes memory rag ingest-files``).

Drive ingestion covers what lives in Google Workspace. This covers the other
half of the corpus: files on disk — notes, exported specs, transcripts, a repo's
docs — including anything a user uploaded to the box through the dashboard's
Files page.

``source_ref`` is the resolved absolute path, so re-ingesting the same file
updates that document in place rather than creating a second copy of it, and an
unchanged file costs nothing (the content hash short-circuits before embedding).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import tarfile
from pathlib import Path, PurePath, PurePosixPath
from typing import Any, BinaryIO, Callable, Iterable, List, Optional, Sequence

#: Suffixes read as UTF-8 text. Deliberately an allowlist: a directory walk
#: would otherwise try to "read" images and binaries and fill the corpus with
#: mojibake. Binary document formats (PDF, DOCX) are reported as skipped with
#: the conversion hint rather than silently dropped.
TEXT_SUFFIXES = frozenset(
    {".md", ".markdown", ".txt", ".rst", ".text", ".csv", ".tsv", ".org"}
)

#: Formats a user most plausibly points this at and that need a conversion step
#: first. Named individually so the skip reason can say what to do.
CONVERTIBLE_SUFFIXES = frozenset({".pdf", ".doc", ".docx", ".rtf", ".odt"})

#: Files above this size are skipped: a multi-megabyte log is thousands of
#: chunks, i.e. an accidental hours-long embedding job and a corpus of noise.
MAX_BYTES = 2_000_000


@dataclass
class FileIngestSummary:
    """What one ``ingest-files`` run did, in reportable terms."""

    seen: int = 0
    ingested: int = 0
    unchanged: int = 0
    skipped: int = 0
    chunks: int = 0
    failures: List[str] = field(default_factory=list)


def _title_for(path: PurePath, text: str) -> str:
    """Prefer the document's own first Markdown H1 over its filename."""
    for line in text.splitlines()[:20]:
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip() or path.name
        if stripped:
            break
    return path.name


def collect_files(
    paths: Sequence[str | Path],
    *,
    recursive: bool = True,
) -> List[Path]:
    """Expand the given paths into an ordered, de-duplicated file list.

    Directories contribute their text files (recursively unless told not to);
    an explicitly named file is always included, whatever its suffix, so the
    caller finds out *why* an unsupported file was skipped instead of having it
    silently filtered out of a directory walk.
    """
    found: List[Path] = []
    seen: set[Path] = set()

    def add(candidate: Path) -> None:
        resolved = candidate.resolve()
        if resolved not in seen:
            seen.add(resolved)
            found.append(resolved)

    for raw in paths:
        path = Path(raw).expanduser()
        if path.is_dir():
            walk: Iterable[Path] = (
                sorted(path.rglob("*")) if recursive else sorted(path.glob("*"))
            )
            for child in walk:
                if child.is_file() and child.suffix.lower() in TEXT_SUFFIXES:
                    add(child)
            continue
        add(path)
    return found


def _suffix_refusal(path: PurePath) -> str:
    suffix = path.suffix.lower()
    if suffix in CONVERTIBLE_SUFFIXES:
        return f"{suffix} is not text — convert it first (e.g. to .md/.txt)"
    if suffix not in TEXT_SUFFIXES:
        return f"unsupported suffix {suffix or '(none)'}"
    return ""


def _decode(data: bytes) -> tuple[str, str]:
    if len(data) > MAX_BYTES:
        return "", f"{len(data)} bytes exceeds the {MAX_BYTES}-byte limit"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "", "not valid UTF-8 text"
    if not text.strip():
        return "", "empty"
    return text, ""


def read_document(path: Path) -> tuple[str, str]:
    """Return ``(text, skip_reason)`` for one file; text is empty when skipped."""
    if not path.exists():
        return "", "no such file"
    if not path.is_file():
        return "", "not a file"
    refusal = _suffix_refusal(path)
    if refusal:
        return "", refusal
    try:
        size = path.stat().st_size
    except OSError as exc:
        return "", f"unreadable: {exc}"
    if size > MAX_BYTES:
        return "", f"{size} bytes exceeds the {MAX_BYTES}-byte limit"
    try:
        data = path.read_bytes()
    except OSError as exc:
        return "", f"unreadable: {exc}"
    return _decode(data)


#: A tar on stdin holds at most this much: the agent's terminal hands the files
#: over this way (deploy/hermes-tools-shim), and one call is one ingest run.
MAX_TAR_FILES = 500
MAX_TAR_BYTES = 64 * 1024 * 1024


def read_tar(stream: BinaryIO, *, recursive: bool = True) -> dict[PurePosixPath, tuple[str, str]]:
    """``{path: (text, skip_reason)}`` for the files in a tar stream.

    The paths named on the command line arrive as a tar made by whoever could
    read them (``hermes memory rag ingest-files -``). Nothing is extracted: the
    member bytes are read into memory, and the member name is only the
    document's identity. The walk rules match :func:`collect_files`: a file
    named directly is always reported, a file found under a named directory
    only when its suffix is text, and only its direct children with
    ``recursive=False``.
    """
    files: dict[PurePosixPath, bytes | None] = {}
    dirs: set[PurePosixPath] = set()
    total = 0
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            name = PurePosixPath("/" + member.name.lstrip("/"))
            if ".." in name.parts:
                raise ValueError(f"refusing tar member {member.name!r}")
            if member.isdir():
                dirs.add(name)
                continue
            if not member.isfile():
                continue
            if len(files) >= MAX_TAR_FILES:
                raise ValueError(f"more than {MAX_TAR_FILES} files in one run")
            if member.size > MAX_BYTES:
                files[name] = None
                continue
            total += member.size
            if total > MAX_TAR_BYTES:
                raise ValueError(f"more than {MAX_TAR_BYTES} bytes in one run")
            handle = archive.extractfile(member)
            files[name] = handle.read() if handle is not None else b""
    tops = {d for d in dirs if not any(p in dirs for p in d.parents)}
    out: dict[PurePosixPath, tuple[str, str]] = {}
    for name in sorted(files):
        top = next((p for p in name.parents if p in tops), None)
        if top is not None and (
            name.suffix.lower() not in TEXT_SUFFIXES
            or (not recursive and name.parent != top)
        ):
            continue
        data = files[name]
        refusal = _suffix_refusal(name)
        if refusal:
            out[name] = ("", refusal)
        elif data is None:
            out[name] = ("", f"exceeds the {MAX_BYTES}-byte limit")
        else:
            out[name] = _decode(data)
    return out


def extract_text_from_bytes(
    filename: str,
    data: bytes,
    content_type: str = "",
) -> tuple[str, str]:
    """Return ``(text, skip_reason)`` for in-memory bytes.

    Mirrors :func:`read_document` but works on bytes the registry already has
    rather than a path on disk — the ``remember-file`` command downloads from
    the bucket, so there is no path to ``stat`` or ``read_text``.

    Text suffixes are decoded as UTF-8 (same allowlist). PDF and DOCX are
    extracted directly via lazy-deps (:data:`TEXT_SUFFIXES` is still the
    allowlist for the disk path, which reports PDFs as "convert first").
    """
    suffix = Path(filename).suffix.lower()
    if not data:
        return "", "empty"
    if suffix in TEXT_SUFFIXES:
        return _decode(data)
    if suffix == ".pdf":
        return _extract_pdf(data)
    if suffix == ".docx":
        return _extract_docx(data)
    if suffix == ".doc":
        return "", ".doc is a legacy binary format — convert to .docx or .pdf first"
    if suffix in CONVERTIBLE_SUFFIXES:
        return "", f"{suffix} is not directly extractable — convert to .pdf, .docx, or .txt first"
    return "", f"unsupported suffix {suffix or '(none)'}"


def _extract_pdf(data: bytes) -> tuple[str, str]:
    """Extract text from a PDF via pypdf (lazy-installed)."""
    try:
        from tools.lazy_deps import ensure
        ensure("rag.pypdf", prompt=False)
    except ImportError:
        pass  # lazy_deps unavailable — fall through to raw import
    except Exception as exc:
        return "", f"pypdf not available: {exc}"
    try:
        import io
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        parts: list[str] = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
        text = "\n".join(parts).strip()
        if not text:
            return "", "PDF contained no extractable text (may be scanned images)"
        return text, ""
    except Exception as exc:
        return "", f"PDF extraction failed: {exc}"


def _extract_docx(data: bytes) -> tuple[str, str]:
    """Extract text from a DOCX via python-docx (lazy-installed)."""
    try:
        from tools.lazy_deps import ensure
        ensure("rag.python_docx", prompt=False)
    except ImportError:
        pass
    except Exception as exc:
        return "", f"python-docx not available: {exc}"
    try:
        import io
        from docx import Document
        doc = Document(io.BytesIO(data))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        text = "\n".join(parts).strip()
        if not text:
            return "", "DOCX contained no extractable text"
        return text, ""
    except Exception as exc:
        return "", f"DOCX extraction failed: {exc}"


async def ingest_files(
    rag,
    principal,
    paths: Sequence[PurePath],
    *,
    source_kind: str = "local",
    progress: Optional[Callable[[PurePath, str], None]] = None,
    project=None,
    read: Callable[[Any], tuple[str, str]] = read_document,
) -> FileIngestSummary:
    """Ingest each file, recording rather than raising per-file problems.

    One unreadable file must not end the run: the remaining documents are the
    reason the command was invoked.

    Documents land ``private:<principal>``, as Drive ingestion's do, and reach
    anyone else only through ``hermes memory rag share``. There is deliberately
    no "ingest as shared" switch: an ingestion run is the worst place for an
    instance-wide disclosure, because it is bulk, unattended and irreversible.
    """
    summary = FileIngestSummary()
    for path in paths:
        summary.seen += 1
        text, skip_reason = read(path)
        if skip_reason:
            summary.skipped += 1
            if progress is not None:
                progress(path, f"skipped ({skip_reason})")
            continue
        try:
            result = await rag.ingest(
                principal,
                source_kind=source_kind,
                source_ref=str(path),
                title=_title_for(path, text),
                text=text,
                **({"project": project} if project is not None else {}),
            )
        except Exception as exc:  # per-file failure, not a run failure
            summary.failures.append(f"{path}: {exc}")
            if progress is not None:
                progress(path, f"failed ({exc})")
            continue
        if result.skipped:
            summary.unchanged += 1
            if progress is not None:
                progress(path, result.reason or "unchanged")
            continue
        summary.ingested += 1
        summary.chunks += result.chunks
        if progress is not None:
            progress(path, f"ingested ({result.chunks} chunks)")
    return summary
