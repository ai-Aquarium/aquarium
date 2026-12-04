"use client";

import { useEffect, useRef } from "react";

import { useT } from "@/i18n";
import { CHAT_CATEGORY_ORDER, type ChatCategory } from "@/lib/chat/categorize";

function CategoryBox({
  category,
  label,
  hint,
  count,
  checked,
  partial = false,
  onChange,
}: {
  category: ChatCategory | "all";
  label: string;
  hint: string;
  count: number;
  checked: boolean;
  partial?: boolean;
  onChange: () => void;
}) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = partial;
  }, [partial]);
  const on = checked || partial;
  return (
    <label
      title={hint}
      data-category={category}
      className={`inline-flex h-8 cursor-pointer select-none items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium focus-within:ring-2 focus-within:ring-[var(--color-accent)] ${
        on
          ? "border-[var(--color-accent)] bg-[var(--color-surface-2)] text-[var(--color-fg)]"
          : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-muted)]"
      }`}
    >
      <input
        ref={ref}
        type="checkbox"
        data-action="filter-category"
        data-category={category}
        data-appmcp-hint={`Show or hide ${label} chats in the list`}
        checked={checked}
        onChange={onChange}
        aria-label={`${label} (${count})`}
        className="h-3.5 w-3.5 shrink-0 accent-[var(--color-accent)]"
      />
      {label}
      <span className="tabular-nums opacity-70">{count}</span>
    </label>
  );
}

/**
 * Category checkboxes above a chat list. Ticked categories are shown; "All"
 * ticks or clears every one and shows a dash when only some are ticked.
 */
export function ChatCategoryFilter({
  selected,
  counts,
  onChange,
  showSavedNote = false,
}: {
  selected: readonly ChatCategory[];
  counts: Record<string, number>;
  onChange: (next: ChatCategory[]) => void;
  showSavedNote?: boolean;
}) {
  const t = useT("chatPage");
  const ticked = new Set(selected);
  const allOn = CHAT_CATEGORY_ORDER.every((c) => ticked.has(c));
  const someOn = !allOn && selected.length > 0;
  const toggle = (c: ChatCategory) =>
    onChange(CHAT_CATEGORY_ORDER.filter((x) => (x === c ? !ticked.has(x) : ticked.has(x))));
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <div role="group" aria-label={t("categories")} data-component="ChatCategoryFilter" className="contents">
        <CategoryBox
          category="all"
          label={t("category.all")}
          hint={t("categoryHint.all")}
          count={counts.all ?? 0}
          checked={allOn}
          partial={someOn}
          onChange={() => onChange(allOn ? [] : [...CHAT_CATEGORY_ORDER])}
        />
        {CHAT_CATEGORY_ORDER.map((c) => (
          <CategoryBox
            key={c}
            category={c}
            label={t(`category.${c}`)}
            hint={t(`categoryHint.${c}`)}
            count={counts[c] ?? 0}
            checked={ticked.has(c)}
            onChange={() => toggle(c)}
          />
        ))}
      </div>
      {showSavedNote ? (
        <span className="text-[11px] text-[var(--color-muted)]">{t("categoriesSaved")}</span>
      ) : null}
    </div>
  );
}
