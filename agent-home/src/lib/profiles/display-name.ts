/**
 * What to call an agent: its optional display name, else its profile name.
 * The profile name stays its identity (directory, alias, routing key), so
 * links, keys and API calls keep using `name`.
 */
export function agentDisplayName(p: { name: string; display_name?: string | null }): string {
  return p.display_name?.trim() || p.name;
}

/** The display name for `name` from a profile list, else `fallback(name)`. */
export function agentDisplayNameFor(
  name: string,
  profiles: ReadonlyArray<{ name: string; display_name?: string | null }>,
  fallback: (name: string) => string = (n) => n,
): string {
  const label = profiles.find((p) => p.name === name)?.display_name?.trim();
  return label || fallback(name);
}
