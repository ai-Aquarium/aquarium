/**
 * One chat attachment upload with real progress and a Cancel that works at
 * any time (every chat composer). POSTs to `/api/chat/upload` over XHR —
 * `fetch` has no upload progress. A file with an upload approval (over the
 * no-approval limit) goes up in chunks instead, naming the approval.
 */
import { parseJsonObject, uploadFailureReason } from "@/lib/chat/upload-error";
import { withApproval } from "@/lib/uploads/approval-client";
import { ChunkedUploadError, newUploadId, uploadInChunks } from "@/lib/uploads/chunked-client";
import type { ChatAttachment } from "@/types";

export type ChatUploadResult =
  | { ok: true; attachment: ChatAttachment }
  | { ok: false; cancelled: boolean; error: string };

export interface ChatUpload {
  done: Promise<ChatUploadResult>;
  /** Stop the upload. Bytes already stored are deleted; resolves `cancelled`. */
  cancel: () => void;
}

export const NO_CONNECTION = "Upload failed: no connection";

function outcome(file: File, status: number, text: string): ChatUploadResult {
  const body = status >= 200 && status < 300 ? parseJsonObject<ChatAttachment>(text) : null;
  if (body?.path) {
    return {
      ok: true,
      attachment: {
        path: body.path,
        name: body.name || file.name,
        content_type: body.content_type || file.type,
        size: typeof body.size === "number" ? body.size : file.size,
      },
    };
  }
  const reason = uploadFailureReason(status, text);
  return {
    ok: false,
    cancelled: false,
    error: reason.startsWith("Upload failed") ? reason : `Upload failed: ${reason}`,
  };
}

/** Delete one of the caller's own unsent uploads; best effort. */
export function deleteChatUpload(path: string): Promise<void> {
  return fetch("/api/chat/upload", {
    method: "DELETE",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ path }),
  }).then(
    () => undefined,
    () => undefined,
  );
}

function failed(message: string): ChatUploadResult {
  return {
    ok: false,
    cancelled: false,
    error: message.startsWith("Upload failed") ? message : `Upload failed: ${message}`,
  };
}

/** An approved big file: chunks to `/api/chat/upload`, resumable by `uploadId`. */
function uploadChatFileChunked(
  file: File,
  onProgress: (loaded: number, total: number) => void,
  sessionId: string | null | undefined,
  approvalId: string,
  uploadId: string | undefined,
): ChatUpload {
  const controller = new AbortController();
  const id = uploadId ?? newUploadId();
  let cancelled = false;
  const cancelledResult: ChatUploadResult = { ok: false, cancelled: true, error: "" };
  const headers: Record<string, string> = {
    "content-type": file.type || "application/octet-stream",
    "x-file-name": encodeURIComponent(file.name),
  };
  if (sessionId) headers["x-session-id"] = encodeURIComponent(sessionId);
  const done = uploadInChunks({
    url: "/api/chat/upload",
    file,
    headers: withApproval(headers, approvalId),
    onProgress,
    signal: controller.signal,
    uploadId: id,
  }).then(
    (data): ChatUploadResult => {
      const result = outcome(file, 200, JSON.stringify(data));
      if (!cancelled) return result;
      if (result.ok) void deleteChatUpload(result.attachment.path);
      return cancelledResult;
    },
    (err): ChatUploadResult => {
      if (cancelled) return cancelledResult;
      return err instanceof ChunkedUploadError ? failed(err.message) : { ok: false, cancelled: false, error: NO_CONNECTION };
    },
  );
  return {
    done,
    cancel: () => {
      if (cancelled) return;
      cancelled = true;
      controller.abort();
      // The server drops the staged bytes (and the stored copy, if any).
      try {
        void fetch("/api/chat/upload", { method: "DELETE", headers: { "x-import-id": id }, keepalive: true }).catch(
          () => undefined,
        );
      } catch {
        // No fetch (tests) — the spool sweep removes it later.
      }
    },
  };
}

export function uploadChatFile(
  file: File,
  onProgress: (loaded: number, total: number) => void,
  /** The conversation the file is for; its storage key is scoped to it. */
  sessionId?: string | null,
  /** The upload approval for a file over the no-approval limit. */
  approval?: { id: string; uploadId?: string },
): ChatUpload {
  if (approval) return uploadChatFileChunked(file, onProgress, sessionId, approval.id, approval.uploadId);
  const xhr = new XMLHttpRequest();
  let cancelled = false;
  let sent = false;
  let settle: (r: ChatUploadResult) => void = () => {};
  const done = new Promise<ChatUploadResult>((resolve) => {
    settle = resolve;
  });
  const cancelledResult: ChatUploadResult = { ok: false, cancelled: true, error: "" };

  xhr.open("POST", "/api/chat/upload");
  xhr.upload.onprogress = (e) => {
    if (!e.lengthComputable || e.total <= 0) return;
    onProgress(e.loaded, e.total);
    if (e.loaded >= e.total) sent = true;
  };
  xhr.upload.onload = () => {
    sent = true;
  };
  xhr.onload = () => {
    const result = outcome(file, xhr.status, xhr.responseText);
    if (!cancelled) {
      settle(result);
      return;
    }
    // Cancelled after the last byte left: the server stored it anyway.
    if (result.ok) void deleteChatUpload(result.attachment.path);
    settle(cancelledResult);
  };
  xhr.onerror = () => settle(cancelled ? cancelledResult : { ok: false, cancelled: false, error: NO_CONNECTION });
  xhr.onabort = () => settle(cancelledResult);

  const form = new FormData();
  form.set("file", file);
  if (sessionId) form.set("sessionId", sessionId);
  xhr.send(form);

  return {
    done,
    cancel: () => {
      if (cancelled) return;
      cancelled = true;
      // Mid-body, aborting leaves the server a broken stream it never stores.
      // Once every byte is sent the server may already be storing it, so wait
      // for its answer and delete what it kept (onload above).
      if (!sent) xhr.abort();
      else settle(cancelledResult);
    },
  };
}
