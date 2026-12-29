export function StatusBanner({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <div className="rounded-lg border border-sky-800 bg-sky-950/60 px-4 py-3 text-sm text-sky-200">
      {message}
    </div>
  );
}
