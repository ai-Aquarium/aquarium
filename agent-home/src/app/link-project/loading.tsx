export default function LinkProjectLoading() {
  return (
    <main className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-6 sm:py-10">
      <div className="flex flex-col gap-4 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 sm:p-6">
        <div className="h-16 animate-pulse rounded-xl bg-[var(--color-surface-2)]" />
        <div className="h-16 animate-pulse rounded-xl bg-[var(--color-surface-2)]" />
        <div className="h-11 animate-pulse rounded-xl bg-[var(--color-surface-2)]" />
        <div className="h-14 animate-pulse rounded-xl bg-[var(--color-surface-2)]" />
      </div>
    </main>
  );
}
