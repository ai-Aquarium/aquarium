"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import {
  DEFAULT_FILE_ROLE,
  fileIdentity,
  newFilesOnly,
  roleToLinkKind,
  type FileRole,
} from "@/components/projects/inputs/inputKinds";
import {
  uploadProjectFile,
  type UploadFn,
  type UploadedLink,
} from "@/components/projects/inputs/uploadProjectFile";
import { newIdempotencyKey } from "@/components/projects/useProjectAction";
import { formatUploadLimit } from "@/lib/chat/upload-limit";
import { uploadLimits } from "@/lib/chat/upload-limit-client";
import {
  approvalRefusedMessage,
  requestUploadApproval,
  waitForUploadApproval,
} from "@/lib/uploads/approval-client";

export type UploadStatus = "queued" | "uploading" | "done" | "failed";

/** Smallest limit Settings → Uploads allows: smaller files skip the lookup. */
const MIN_LIMIT_BYTES = 1024 * 1024;

/** Whether a file may go up: no approval needed, approved (its id), or refused. */
type ApprovalOutcome = { approvalId?: string } | { error: string };

/**
 * Files sent at once per queue. Each upload holds several database
 * connections in turn on the server, and the box's pool is small (20), so
 * sending 100+ files at once made most of them fail with a 500.
 */
export const MAX_PARALLEL_UPLOADS = 3;

export interface UploadItem {
  id: string;
  identity: string;
  file: File;
  role: FileRole;
  status: UploadStatus;
  /** 0..1 while uploading. */
  progress: number;
  /** Started but waiting for a free upload slot. */
  waiting?: boolean;
  /** Over the no-approval limit and waiting for an owner or admin to approve it. */
  awaitingApproval?: boolean;
  error: string | null;
  /** Fixed per file: a retry re-sends the same key. */
  key: string;
  link: UploadedLink | null;
}

export interface UploadQueue {
  items: UploadItem[];
  /** Queue files; the same file dropped again is ignored. Returns what was added. */
  add: (files: Iterable<File>, role?: FileRole) => UploadItem[];
  setRole: (id: string, role: FileRole) => void;
  /** Drop a file that is not uploading or uploaded. */
  remove: (id: string) => void;
  /** Upload everything not yet uploaded (queued or failed). Resolves true when all are done. */
  uploadPending: (slug: string) => Promise<boolean>;
  retry: (id: string, slug: string) => Promise<boolean>;
  uploading: boolean;
  failedCount: number;
}

/**
 * At most {@link MAX_PARALLEL_UPLOADS} files go up at once; the rest wait
 * their turn. One upload per file, ever: each file has a synchronous in-flight lock and a
 * fixed idempotency key, a finished file is never sent again, and a second
 * drop of the same file is ignored. With `autoUploadSlug` files go up as soon
 * as they are added (the Inputs tab); without it they wait for
 * `uploadPending(slug)` (the wizard, which has no project yet).
 */
export function useUploadQueue({
  upload = uploadProjectFile,
  autoUploadSlug,
  onUploaded,
  dropDone = false,
}: {
  upload?: UploadFn;
  autoUploadSlug?: string;
  onUploaded?: (link: UploadedLink, item: UploadItem) => void;
  /** Remove a file from the queue once it is uploaded (the list shows it instead). */
  dropDone?: boolean;
} = {}): UploadQueue {
  const itemsRef = useRef<UploadItem[]>([]);
  const inFlight = useRef(new Map<string, Promise<boolean>>());
  const activeUploads = useRef(0);
  const slotWaiters = useRef<(() => void)[]>([]);
  /** Per big file: its approval (one request per batch of big files sent together). */
  const approvals = useRef(new Map<string, Promise<ApprovalOutcome>>());
  const [items, setItems] = useState<UploadItem[]>([]);
  const onUploadedRef = useRef(onUploaded);
  useEffect(() => {
    onUploadedRef.current = onUploaded;
  }, [onUploaded]);

  const commit = useCallback((next: UploadItem[]) => {
    itemsRef.current = next;
    setItems(next);
  }, []);

  const patch = useCallback(
    (id: string, change: Partial<UploadItem>) => {
      commit(itemsRef.current.map((item) => (item.id === id ? { ...item, ...change } : item)));
    },
    [commit],
  );

  /**
   * Ask once for every big file in `list` that has no approval yet (one
   * upload operation); each file's upload waits on its entry. A refused or
   * failed request is forgotten, so a retry asks again.
   */
  const ensureApprovals = useCallback(
    (list: UploadItem[], target: string | null) => {
      const need = list.filter((i) => i.file.size > MIN_LIMIT_BYTES && !approvals.current.has(i.id));
      if (need.length === 0) return;
      const batch = (async (): Promise<Map<string, ApprovalOutcome>> => {
        const out = new Map<string, ApprovalOutcome>();
        const limits = await uploadLimits();
        if (!limits) return out;
        const big: UploadItem[] = [];
        for (const item of need) {
          if (item.file.size > limits.approvedMaxBytes) {
            out.set(item.id, { error: `Over the ${formatUploadLimit(limits.approvedMaxBytes)} upload limit.` });
          } else if (item.file.size > limits.maxBytes) {
            big.push(item);
          }
        }
        if (big.length === 0) return out;
        const ids = new Set(big.map((i) => i.id));
        const mark = (awaitingApproval: boolean) =>
          commit(itemsRef.current.map((i) => (ids.has(i.id) ? { ...i, awaitingApproval } : i)));
        mark(true);
        try {
          const asked = await requestUploadApproval(
            "project",
            target,
            big.map((i) => ({ name: i.file.name, size: i.file.size })),
          );
          const answer = await waitForUploadApproval(asked);
          const outcome: ApprovalOutcome =
            answer?.status === "approved"
              ? { approvalId: answer.id }
              : { error: `${approvalRefusedMessage(answer?.status ?? "expired")}.` };
          for (const item of big) out.set(item.id, outcome);
        } catch (err) {
          const error = err instanceof Error ? err.message : "Could not ask for upload approval.";
          for (const item of big) out.set(item.id, { error });
        } finally {
          mark(false);
        }
        return out;
      })();
      for (const item of need) {
        approvals.current.set(
          item.id,
          batch.then((m) => {
            const outcome = m.get(item.id) ?? {};
            if (!("approvalId" in outcome) || !outcome.approvalId) approvals.current.delete(item.id);
            return outcome;
          }),
        );
      }
    },
    [commit],
  );

  const sendOne = useCallback(
    async (slug: string, id: string, item: UploadItem, approvalId?: string): Promise<boolean> => {
      const res = await upload({
        slug,
        file: item.file,
        kind: roleToLinkKind(item.role),
        idempotencyKey: item.key,
        onProgress: (fraction) => patch(id, { progress: fraction }),
        ...(approvalId ? { approvalId } : {}),
      });
      if (!res.ok || !res.data) {
        patch(id, { status: "failed", error: res.error ?? "Could not upload the file." });
        return false;
      }
      const link = res.data;
      const done = { ...item, status: "done" as const, progress: 1, error: null, link };
      if (dropDone) {
        commit(itemsRef.current.filter((i) => i.id !== id));
      } else {
        patch(id, { status: "done", progress: 1, error: null, link });
      }
      onUploadedRef.current?.(link, done);
      return true;
    },
    [commit, dropDone, patch, upload],
  );

  /** Send one file in an upload slot (at most MAX_PARALLEL_UPLOADS at once). */
  const runInSlot = useCallback(
    async (slug: string, id: string, item: UploadItem, approvalId?: string): Promise<boolean> => {
      if (activeUploads.current >= MAX_PARALLEL_UPLOADS) {
        // A finishing upload hands its slot straight to the next waiter.
        patch(id, { waiting: true });
        await new Promise<void>((resolve) => slotWaiters.current.push(resolve));
        patch(id, { waiting: false });
      } else {
        activeUploads.current += 1;
      }
      try {
        return await sendOne(slug, id, item, approvalId);
      } finally {
        const next = slotWaiters.current.shift();
        if (next) next();
        else activeUploads.current -= 1;
      }
    },
    [patch, sendOne],
  );

  const uploadOne = useCallback(
    (slug: string, id: string): Promise<boolean> => {
      const running = inFlight.current.get(id);
      if (running) return running;
      const item = itemsRef.current.find((i) => i.id === id);
      if (!item) return Promise.resolve(false);
      if (item.status === "done") return Promise.resolve(true);
      const approval = approvals.current.get(id);
      // Shown at once, so a full queue reads "Waiting to upload…" immediately.
      const mustWait = !approval && activeUploads.current >= MAX_PARALLEL_UPLOADS;
      patch(id, { status: "uploading", progress: 0, error: null, waiting: mustWait });
      const promise = (async () => {
        try {
          // A big file waits for its approval first, without holding an upload slot.
          const outcome = approval ? await approval : {};
          if ("error" in outcome) {
            patch(id, { status: "failed", error: outcome.error });
            return false;
          }
          return await runInSlot(slug, id, item, outcome.approvalId);
        } finally {
          inFlight.current.delete(id);
        }
      })();
      inFlight.current.set(id, promise);
      return promise;
    },
    [patch, runInSlot],
  );

  const add = useCallback(
    (files: Iterable<File>, role: FileRole = DEFAULT_FILE_ROLE) => {
      const fresh = newFilesOnly(
        itemsRef.current.map((i) => i.identity),
        files,
      ).map(
        (file): UploadItem => ({
          id: newIdempotencyKey(),
          identity: fileIdentity(file),
          file,
          role,
          status: "queued",
          progress: 0,
          error: null,
          key: newIdempotencyKey(),
          link: null,
        }),
      );
      if (fresh.length === 0) return [];
      commit([...itemsRef.current, ...fresh]);
      if (autoUploadSlug) {
        ensureApprovals(fresh, autoUploadSlug);
        for (const item of fresh) void uploadOne(autoUploadSlug, item.id);
      }
      return fresh;
    },
    [autoUploadSlug, commit, ensureApprovals, uploadOne],
  );

  const setRole = useCallback(
    (id: string, role: FileRole) => {
      const item = itemsRef.current.find((i) => i.id === id);
      if (!item || item.status === "uploading" || item.status === "done") return;
      patch(id, { role });
    },
    [patch],
  );

  const remove = useCallback(
    (id: string) => {
      const item = itemsRef.current.find((i) => i.id === id);
      if (!item || item.status === "uploading" || item.status === "done") return;
      commit(itemsRef.current.filter((i) => i.id !== id));
    },
    [commit],
  );

  const uploadPending = useCallback(
    async (slug: string) => {
      const pending = itemsRef.current.filter((i) => i.status !== "done" && !inFlight.current.has(i.id));
      ensureApprovals(pending, slug);
      const ids = itemsRef.current.filter((i) => i.status !== "done").map((i) => i.id);
      const results = await Promise.all(ids.map((id) => uploadOne(slug, id)));
      return results.every(Boolean);
    },
    [ensureApprovals, uploadOne],
  );

  const retry = useCallback(
    (id: string, slug: string) => {
      const item = itemsRef.current.find((i) => i.id === id);
      if (item && !inFlight.current.has(id)) ensureApprovals([item], slug);
      return uploadOne(slug, id);
    },
    [ensureApprovals, uploadOne],
  );

  return {
    items,
    add,
    setRole,
    remove,
    uploadPending,
    retry,
    uploading: items.some((i) => i.status === "uploading"),
    failedCount: items.filter((i) => i.status === "failed").length,
  };
}
