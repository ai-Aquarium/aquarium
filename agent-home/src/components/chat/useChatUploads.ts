"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { deleteChatUpload, uploadChatFile, type ChatUpload } from "@/lib/chat/upload-chat-file";
import { formatUploadLimit } from "@/lib/chat/upload-limit";
import { uploadLimits } from "@/lib/chat/upload-limit-client";
import {
  approvalRefusedMessage,
  requestUploadApproval,
  waitForUploadApproval,
} from "@/lib/uploads/approval-client";
import { newUploadId } from "@/lib/uploads/chunked-client";
import type { ChatAttachment } from "@/types";

/** Smallest limit Settings → Uploads allows: smaller files skip the lookup. */
const MIN_LIMIT_BYTES = 1024 * 1024;

/** `approval`: over the no-approval limit, waiting for an owner or admin. */
export type UploadStatus = "approval" | "queued" | "uploading" | "done" | "failed";

export interface UploadItem {
  id: string;
  name: string;
  size: number;
  status: UploadStatus;
  loaded: number;
  total: number;
  attachment?: ChatAttachment;
  error?: string;
  /** Failed for a reason another try can fix (not "too big"). */
  retryable?: boolean;
  /** The approved operation this file belongs to (files over the no-approval limit). */
  approvalId?: string;
  /** Fixed per file, so a retried chunked upload resumes and re-spends its approval for free. */
  uploadId: string;
  file: File;
}

/**
 * A chat composer's attachments: files upload one after another with
 * progress, each can be cancelled at any time (its server copy is deleted),
 * and new picks join the queue while others run. Only finished files go
 * with the message.
 */
export function useChatUploads(sessionId: string | null = null) {
  const [items, setItems] = useState<UploadItem[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const itemsRef = useRef<UploadItem[]>([]);
  const handles = useRef(new Map<string, ChatUpload>());
  /** One wait per approval request, aborted when its files are all gone. */
  const approvalWaits = useRef(new Map<AbortController, string[]>());
  const nextId = useRef(0);
  const sessionRef = useRef(sessionId);
  useEffect(() => {
    sessionRef.current = sessionId;
  }, [sessionId]);

  const update = useCallback((fn: (prev: UploadItem[]) => UploadItem[]) => {
    itemsRef.current = fn(itemsRef.current);
    setItems(itemsRef.current);
  }, []);
  const patch = useCallback(
    (id: string, changes: Partial<UploadItem>) =>
      update((prev) => prev.map((i) => (i.id === id ? { ...i, ...changes } : i))),
    [update],
  );

  // The finished upload's callback starts the next one through this ref.
  const pumpRef = useRef<() => void>(() => {});
  const pump = useCallback(() => {
    if (itemsRef.current.some((i) => i.status === "uploading")) return;
    const next = itemsRef.current.find((i) => i.status === "queued");
    if (!next) return;
    patch(next.id, { status: "uploading", loaded: 0, total: next.size });
    const handle = uploadChatFile(
      next.file,
      (loaded, total) => patch(next.id, { loaded, total }),
      sessionRef.current,
      next.approvalId ? { id: next.approvalId, uploadId: next.uploadId } : undefined,
    );
    handles.current.set(next.id, handle);
    void handle.done.then((result) => {
      handles.current.delete(next.id);
      if (!itemsRef.current.some((i) => i.id === next.id)) return pumpRef.current();
      if (result.ok) {
        patch(next.id, { status: "done", attachment: result.attachment, loaded: next.size });
      } else if (!result.cancelled) {
        patch(next.id, { status: "failed", error: result.error, retryable: true });
      }
      pumpRef.current();
    });
  }, [patch]);
  useEffect(() => {
    pumpRef.current = pump;
  }, [pump]);

  // Leaving the page stops whatever is still on the wire.
  useEffect(() => {
    const live = handles.current;
    const waits = approvalWaits.current;
    return () => {
      for (const h of live.values()) h.cancel();
      live.clear();
      for (const c of waits.keys()) c.abort();
      waits.clear();
    };
  }, []);

  /** Ask once for every big file picked together, then queue them when approved. */
  const askApproval = useCallback(
    async (big: UploadItem[]) => {
      const ids = big.map((i) => i.id);
      const controller = new AbortController();
      approvalWaits.current.set(controller, ids);
      const refuse = (error: string) =>
        update((prev) =>
          prev.map((i) => (ids.includes(i.id) ? { ...i, status: "failed", error, retryable: false } : i)),
        );
      try {
        const asked = await requestUploadApproval(
          "chat",
          sessionRef.current,
          big.map((i) => ({ name: i.name, size: i.size })),
        );
        const answer = await waitForUploadApproval(asked, { signal: controller.signal });
        if (!answer) return;
        if (answer.status !== "approved") return refuse(approvalRefusedMessage(answer.status));
        update((prev) =>
          prev.map((i) => (ids.includes(i.id) ? { ...i, status: "queued", approvalId: answer.id } : i)),
        );
        pumpRef.current();
      } catch (err) {
        refuse(err instanceof Error ? err.message : "Could not ask for upload approval");
      } finally {
        approvalWaits.current.delete(controller);
      }
    },
    [update],
  );

  const add = useCallback(
    async (files: File[]) => {
      setNote(null);
      const limits = files.some((f) => f.size > MIN_LIMIT_BYTES) ? await uploadLimits() : null;
      const added = files.map((file): UploadItem => {
        const tooBig = limits !== null && file.size > limits.approvedMaxBytes;
        const needsApproval = limits !== null && !tooBig && file.size > limits.maxBytes;
        nextId.current += 1;
        return {
          id: `u${nextId.current}`,
          name: file.name,
          size: file.size,
          status: tooBig ? "failed" : needsApproval ? "approval" : "queued",
          loaded: 0,
          total: file.size,
          error: tooBig && limits ? `Over the ${formatUploadLimit(limits.approvedMaxBytes)} upload limit` : undefined,
          retryable: false,
          uploadId: newUploadId(),
          file,
        };
      });
      update((prev) => [...prev, ...added]);
      const big = added.filter((i) => i.status === "approval");
      if (big.length) void askApproval(big);
      pump();
    },
    [askApproval, pump, update],
  );

  /** Stop waiting for an approval nobody needs any more. */
  const dropApprovalWaits = useCallback(() => {
    const live = new Set(itemsRef.current.map((i) => i.id));
    for (const [controller, ids] of approvalWaits.current) {
      if (!ids.some((id) => live.has(id))) {
        controller.abort();
        approvalWaits.current.delete(controller);
      }
    }
  }, []);

  /** Stop a queued or running upload; nothing of it is kept. */
  const cancel = useCallback(
    (id: string) => {
      const item = itemsRef.current.find((i) => i.id === id);
      if (!item) return;
      handles.current.get(id)?.cancel();
      handles.current.delete(id);
      if (item.attachment) void deleteChatUpload(item.attachment.path);
      update((prev) => prev.filter((i) => i.id !== id));
      dropApprovalWaits();
      setNote(`Upload of ${item.name} cancelled. Nothing was kept.`);
      pump();
    },
    [dropApprovalWaits, pump, update],
  );

  /** Take a finished or failed file out of the message. */
  const remove = useCallback(
    (id: string) => {
      const item = itemsRef.current.find((i) => i.id === id);
      if (!item) return;
      if (item.attachment) void deleteChatUpload(item.attachment.path);
      update((prev) => prev.filter((i) => i.id !== id));
    },
    [update],
  );

  const retry = useCallback(
    (id: string) => {
      patch(id, { status: "queued", error: undefined, loaded: 0 });
      pump();
    },
    [patch, pump],
  );

  /** Show already-stored files (handed over, or given back after a failed send) as finished. */
  const seed = useCallback(
    (attachments: ChatAttachment[]) => {
      if (attachments.length === 0) return;
      const added = attachments.map((attachment): UploadItem => {
        nextId.current += 1;
        const size = attachment.size ?? 0;
        return {
          id: `u${nextId.current}`,
          name: attachment.name,
          size,
          status: "done",
          loaded: size,
          total: size,
          attachment,
          uploadId: newUploadId(),
          file: new File([], attachment.name, { type: attachment.content_type }),
        };
      });
      update((prev) => [...added, ...prev]);
    },
    [update],
  );

  /** Hand the finished files to a send: they leave the box, their stored copies stay. */
  const take = useCallback((): ChatAttachment[] => {
    const sent = itemsRef.current.flatMap((i) => (i.status === "done" && i.attachment ? [i.attachment] : []));
    update((prev) => prev.filter((i) => i.status !== "done"));
    return sent;
  }, [update]);

  const attachments = items.flatMap((i) => (i.status === "done" && i.attachment ? [i.attachment] : []));
  return {
    items,
    note,
    add,
    cancel,
    remove,
    retry,
    seed,
    take,
    attachments,
    busy: items.some((i) => i.status === "approval" || i.status === "queued" || i.status === "uploading"),
    failed: items.filter((i) => i.status === "failed").length,
  };
}
