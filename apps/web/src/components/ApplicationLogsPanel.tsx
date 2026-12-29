import type { ApplicationLogRead } from "@/lib/api";

export function ApplicationLogsPanel({
  logs,
  onClose,
}: {
  logs: ApplicationLogRead[];
  onClose: () => void;
}) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-2 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-white">Application Logs</h2>
        <button
          type="button"
          onClick={onClose}
          className="text-xs text-slate-400 hover:text-white"
        >
          Close
        </button>
      </div>
      {logs.length === 0 ? (
        <p className="text-xs text-slate-400">No logs recorded.</p>
      ) : (
        <ul className="space-y-1.5 text-xs">
          {logs.map((logEntry) => (
            <li key={logEntry.id} className="text-slate-300">
              <span className="font-mono text-slate-500">[{logEntry.level}]</span>{" "}
              <span className="font-medium text-sky-300">{logEntry.event}</span>: {logEntry.detail}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
