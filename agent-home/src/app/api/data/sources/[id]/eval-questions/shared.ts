import { NextResponse } from "next/server";

/** A test question's body: both fields as text (Hermes checks they're filled in and not too long). */
export function questionBody(body: Record<string, unknown>): { question: string; expected: string } | NextResponse {
  if (typeof body.question !== "string" || typeof body.expected !== "string") {
    return NextResponse.json({ error: "invalid_body", detail: "Give the question and the answer you expect." }, { status: 400 });
  }
  return { question: body.question, expected: body.expected };
}
