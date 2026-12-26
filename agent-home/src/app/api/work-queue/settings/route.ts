/**
 * PUT /api/work-queue/settings — update box-wide queue capacity, aging interval,
 * or default priorities (owner/admin only).
 */
import { NextResponse } from "next/server";

import { forwardWorkQueue } from "@/app/api/work-queue/proxy";
import { BAD_JSON, readJsonBody, refuse } from "@/lib/api/admin-route";
import { apiClientForRequest, getPrincipal } from "@/lib/auth/principal";
import { canAdminister } from "@/lib/auth/roles";
import type { WorkQueueRole, WorkQueueSettingsPatch } from "@/types";

const ROLES: readonly WorkQueueRole[] = ["owner", "admin", "member", "viewer"];

function invalid(detail: string): NextResponse {
  return NextResponse.json({ error: "invalid_settings", detail }, { status: 422 });
}

function intInRange(value: unknown, min: number, max: number): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= min && value <= max;
}

export async function PUT(request: Request): Promise<NextResponse> {
  const principal = await getPrincipal();
  if (!principal || !canAdminister(principal)) return refuse(principal);
  const body = await readJsonBody(request);
  if (!body) return BAD_JSON();

  const patch: WorkQueueSettingsPatch = {};

  if ("max_running" in body) {
    if (!intInRange(body.max_running, 1, 20)) {
      return invalid("max_running must be an integer from 1 to 20.");
    }
    patch.max_running = body.max_running;
  }

  if ("aging_minutes" in body) {
    if (!intInRange(body.aging_minutes, 1, 60)) {
      return invalid("aging_minutes must be an integer from 1 to 60.");
    }
    patch.aging_minutes = body.aging_minutes;
  }

  if ("system_priority" in body) {
    if (!intInRange(body.system_priority, 1, 5)) {
      return invalid("system_priority must be an integer from 1 to 5.");
    }
    patch.system_priority = body.system_priority;
  }

  if ("role_priority" in body) {
    const raw = body.role_priority;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      return invalid("role_priority must be an object mapping roles to 1..5.");
    }
    const next: Partial<Record<WorkQueueRole, number>> = {};
    for (const [role, val] of Object.entries(raw as Record<string, unknown>)) {
      if (!ROLES.includes(role as WorkQueueRole)) {
        return invalid(`Unknown role "${role}".`);
      }
      if (!intInRange(val, 1, 5)) {
        return invalid(`Priority for ${role} must be an integer from 1 to 5.`);
      }
      next[role as WorkQueueRole] = val;
    }
    patch.role_priority = next;
  }

  if ("resources" in body) {
    const raw = body.resources;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      return invalid("resources must be an object mapping resource names to { max_running }.");
    }
    const nextRes: Record<string, { max_running: number }> = {};
    for (const [resName, resVal] of Object.entries(raw as Record<string, unknown>)) {
      if (!resVal || typeof resVal !== "object" || Array.isArray(resVal)) {
        return invalid(`resources.${resName} must be an object with max_running.`);
      }
      const cap = (resVal as Record<string, unknown>).max_running;
      if (!intInRange(cap, 1, 20)) {
        return invalid(`resources.${resName}.max_running must be an integer from 1 to 20.`);
      }
      nextRes[resName] = { max_running: cap };
    }
    patch.resources = nextRes;
  }

  if (Object.keys(patch).length === 0) {
    return invalid("Provide at least one setting to update.");
  }

  const client = await apiClientForRequest();
  return forwardWorkQueue(() => client.updateWorkQueueSettings(patch));
}
