"use client";

import type { Tool } from "@/types";

import { appIconColor, appIconHex } from "./appIconColor";
import { AppKindCornerBadge } from "./AppKindBadge";
import { HealthDot } from "./HealthDot";
import { monogram, type AppKind, type HealthState, type ProviderId } from "./toolsModel";

/**
 * A 64px app icon. Internal apps are a SOLID rounded square with a House corner
 * badge; External apps are an OUTLINED circle with an Arrow-leaving-box corner
 * badge — the shape, fill and badge differ, so the difference never rests on colour.
 */
export function AppIcon({
  tool,
  kind,
  health,
  size = 64,
}: {
  tool: Tool;
  kind: AppKind;
  provider?: ProviderId;
  health: HealthState;
  size?: number;
}) {
  const resolvedKind =
    tool.app_kind === "external"
      ? "external"
      : tool.app_kind === "internal"
        ? "internal"
        : kind === "external"
          ? "external"
          : "internal";
  const color = appIconHex(appIconColor(tool.name, tool.icon_color));
  const image =
    (tool.icon_source === "uploaded" || tool.icon_source === "favicon") && tool.icon_asset_id
      ? `/api/files/${encodeURIComponent(tool.icon_asset_id)}/content`
      : null;
  const glyph = tool.icon?.trim() || monogram(tool);
  const shape =
    resolvedKind === "internal"
      ? "rounded-[22%] text-white"
      : "rounded-full border-2 bg-[var(--color-surface)]";
  const style =
    resolvedKind === "internal"
      ? { width: size, height: size, background: color }
      : { width: size, height: size, borderColor: color, color };
  const badgeSize = size <= 28 ? "sm" : size >= 56 ? "lg" : "md";

  return (
    <span
      data-component="AppIcon"
      data-kind={kind}
      data-app-kind={resolvedKind}
      className="relative inline-block"
      style={{ width: size, height: size }}
    >
      <span
        data-shape={resolvedKind === "internal" ? "squircle" : "circle"}
        className={`flex items-center justify-center overflow-hidden text-xl font-semibold ${shape}`}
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
      <AppKindCornerBadge kind={resolvedKind} size={badgeSize} className="absolute -bottom-1 -right-1" />
      <HealthDot state={health} className="absolute -right-0.5 -top-0.5" />
    </span>
  );
}
