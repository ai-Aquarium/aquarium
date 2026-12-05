/**
 * Every chat window renders its messages with the shared `ChatTranscript`
 * and takes input through the shared `Composer`. A chat window here is any
 * component that drives a conversation (the shared chat hook, the Skills Lab
 * hook or the chat stream); none may render its own message bubbles or text
 * box. Extend the shared components instead of copying them.
 */
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

const ROOT = path.resolve(__dirname, "../../..");
const SCANNED = ["src/components", "src/app"];

/** Imports that make a component a chat window. */
const CONVERSATION_SOURCES = [
  /from "@\/components\/chat\/useChatConversation"/,
  /from "@\/components\/skills\/useLabChat"/,
  /from "@\/lib\/chat\/stream"/,
];
/** The one place that renders message bubbles in a list. */
const TRANSCRIPT = "src/components/chat/ChatTranscript.tsx";
/** The one chat text box. */
const COMPOSER = "src/components/chat/Composer.tsx";
/** Text fields that are part of a setup form, not the chat's message box. */
const FORM_TEXTAREAS: Record<string, number> = {
  // The "What should the skill do?" goal, filled in before the chat starts.
  "src/components/projects/skills/CreateSkillSheet.tsx": 1,
};

function sources(): { file: string; text: string }[] {
  const out: { file: string; text: string }[] = [];
  const walk = (dir: string) => {
    for (const entry of readdirSync(path.join(ROOT, dir), { withFileTypes: true })) {
      const rel = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(rel);
      else if (/\.tsx?$/.test(entry.name) && !/\.test\.tsx?$|\.test-utils\.tsx?$/.test(entry.name))
        out.push({ file: rel.split(path.sep).join("/"), text: readFileSync(path.join(ROOT, rel), "utf8") });
    }
  };
  for (const dir of SCANNED) walk(dir);
  return out;
}

const all = sources();
const renders = (text: string, tag: string) => new RegExp(`<${tag}[\\s/>]`).test(text);
const count = (text: string, tag: string) => text.match(new RegExp(`<${tag}[\\s/>]`, "g"))?.length ?? 0;
const chatWindows = all.filter(
  ({ file, text }) => /\.tsx$/.test(file) && renders(text, "[A-Za-z]") && CONVERSATION_SOURCES.some((re) => re.test(text)),
);

describe("one chat window UI", () => {
  it("finds the chat windows it guards", () => {
    const found = chatWindows.map((w) => w.file);
    for (const known of [
      "src/components/chat/ChatConversationView.tsx",
      "src/components/coral/LeadChatHost.tsx",
      "src/components/skills/SkillImprovePanel.tsx",
      "src/components/projects/skills/ImproveSkillSheet.tsx",
      "src/components/projects/skills/CreateSkillSheet.tsx",
    ])
      expect(found).toContain(known);
  });

  it("only the shared transcript renders message bubbles", () => {
    const own = all.filter(({ file, text }) => file !== TRANSCRIPT && renders(text, "MessageBubble")).map((w) => w.file);
    expect(own, "render messages with <ChatTranscript> instead").toEqual([]);
  });

  it("chat windows use the shared Composer, not their own text box", () => {
    const own = chatWindows
      .filter(({ file, text }) => file !== COMPOSER && count(text, "textarea") > (FORM_TEXTAREAS[file] ?? 0))
      .map((w) => w.file);
    expect(own, "take input through <Composer> instead").toEqual([]);
  });
});
