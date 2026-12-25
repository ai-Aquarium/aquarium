"use client";

import { useT } from "@/i18n/client";

import { appIconColor, appIconHex } from "./appIconColor";

export type ResolvedAppKind = "internal" | "external";

export function HouseGlyph({ size = 12, className = "" }: { size?: number; className?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <path d="M3 10.5L12 3l9 7.5" />
      <path d="M5 9.5V20a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9.5" />
      <path d="M9.5 21V14h5v7" />
    </svg>
  );
}

export function ExternalGlyph({ size = 12, className = "" }: { size?: number; className?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
      <polyline points="15 3 21 3 21 9" />
      <line x1="10" y1="14" x2="21" y2="3" />
    </svg>
  );
}

/**
 * Corner badge on an app icon (House for Internal app, Arrow-leaving-box for External app).
 * Carries explicit `aria-label` and `title` so the kind never relies on colour alone.
 */
export function AppKindCornerBadge({
  kind,
  size = "md",
  className = "",
}: {
  kind: ResolvedAppKind;
  size?: "sm" | "md" | "lg";
  className?: string;
}) {
  const t = useT("tools");
  const label = kind === "external" ? t("kind.external") : t("kind.internal");
  const boxClass =
    size === "sm"
      ? "h-3.5 w-3.5"
      : size === "lg"
        ? "h-5 w-5"
        : "h-4 w-4";
  const glyphSize = size === "sm" ? 8 : size === "lg" ? 11 : 9;
  const toneClass =
    kind === "external"
      ? "border-[var(--color-accent)]/60 bg-[var(--color-surface)] text-[var(--color-accent)]"
      : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-fg)]";

  return (
    <span
      data-component="AppKindBadge"
      data-app-kind={kind}
      role="img"
      aria-label={label}
      title={label}
      className={`inline-flex items-center justify-center rounded-full border shadow-sm ${boxClass} ${toneClass} ${className}`}
    >
      {kind === "external" ? <ExternalGlyph size={glyphSize} /> : <HouseGlyph size={glyphSize} />}
    </span>
  );
}

/**
 * Explicit text pill ("Internal app" / "External app") with matching icon glyph.
 */
export function AppKindPill({
  kind,
  className = "",
}: {
  kind: ResolvedAppKind;
  className?: string;
}) {
  const t = useT("tools");
  const label = kind === "external" ? t("kind.external") : t("kind.internal");
  const toneClass =
    kind === "external"
      ? "border-[var(--color-accent)]/40 bg-[var(--color-accent)]/12 text-[var(--color-accent)]"
      : "border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-fg)]";

  return (
    <span
      data-component="AppKindPill"
      data-app-kind={kind}
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-tight ${toneClass} ${className}`}
    >
      {kind === "external" ? <ExternalGlyph size={11} /> : <HouseGlyph size={11} />}
      <span>{label}</span>
    </span>
  );
}

function monogramOf(display: string): string {
  const words = display.split(/[\s_-]+/).filter(Boolean);
  const letters = words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? "?").slice(0, 2);
  return letters.toUpperCase();
}

/**
 * Consistent app icon with Internal (solid squircle + House badge) or
 * External (outlined circle + Arrow-leaving-box badge) visual encoding at any size.
 */
export function AppKindIcon({
  name,
  displayName,
  kind,
  icon,
  iconColor,
  iconSource,
  iconAssetId,
  size = 40,
  dotClass,
}: {
  name: string;
  displayName?: string | null;
  kind: ResolvedAppKind;
  icon?: string | null;
  iconColor?: string | null;
  iconSource?: string | null;
  iconAssetId?: string | null;
  size?: number;
  dotClass?: string | null;
}) {
  const label = displayName?.trim() || name;
  const color = appIconHex(appIconColor(name, iconColor));
  const image =
    (iconSource === "uploaded" || iconSource === "favicon") && iconAssetId
      ? `/api/files/${encodeURIComponent(iconAssetId)}/content`
      : null;
  const glyph = icon?.trim() || monogramOf(label);
  const shape =
    kind === "internal"
      ? "rounded-[22%] text-white"
      : "rounded-full border-2 bg-[var(--color-surface)]";
  const textSize = size <= 28 ? "text-[11px]" : size <= 40 ? "text-sm" : size <= 48 ? "text-base" : "text-xl";
  const badgeSize: "sm" | "md" | "lg" = size <= 28 ? "sm" : size >= 56 ? "lg" : "md";
  const style =
    kind === "internal"
      ? { width: size, height: size, background: color }
      : { width: size, height: size, borderColor: color, color };

  return (
    <span
      data-component="AppKindIcon"
      data-app-kind={kind}
      className="relative inline-flex shrink-0"
      style={{ width: size, height: size }}
    >
      <span
        data-shape={kind === "internal" ? "squircle" : "circle"}
        className={`flex h-full w-full items-center justify-center overflow-hidden font-semibold ${textSize} ${shape}`}
        style={style}
        aria-hidden="true"
      >
        {image ? (
          // eslint-disable-next-line @next/next/no-img-element -- user asset, already sized
          <img src={image} alt="" className="h-full w-full object-cover" />
        ) : (
          glyph
        )}
      </span>
      <AppKindCornerBadge
        kind={kind}
        size={badgeSize}
        className="absolute -bottom-1 -right-1"
      />
      {dotClass ? (
        <span
          aria-hidden="true"
          className={`absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full border-2 border-[var(--color-surface)] ${dotClass}`}
        />
      ) : null}
    </span>
  );
}
