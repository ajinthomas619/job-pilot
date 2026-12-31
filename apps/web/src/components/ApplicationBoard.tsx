import { VirtualList } from "@/components/VirtualList";
import type { ApplicationRead, PipelineStatus } from "@/lib/api";
import { PIPELINE_STATUS } from "@/lib/constants";

const BOARD_COLUMNS: { status: PipelineStatus; title: string; accent: string }[] = [
  { status: PIPELINE_STATUS.DISCOVERED, title: "Discovered", accent: "border-t-zinc-600" },
  { status: PIPELINE_STATUS.MATCHED, title: "Matched", accent: "border-t-sky-500" },
  { status: PIPELINE_STATUS.DRAFTED, title: "Drafted", accent: "border-t-indigo-500" },
  { status: PIPELINE_STATUS.NEEDS_INPUT, title: "Needs Input", accent: "border-t-amber-500" },
  {
    status: PIPELINE_STATUS.NEEDS_VERIFICATION,
    title: "Needs Verification",
    accent: "border-t-orange-500",
  },
  { status: PIPELINE_STATUS.SUBMITTED, title: "Submitted", accent: "border-t-emerald-500" },
];

export function ApplicationBoard({
  applications,
  onInspect,
  onLoadMore,
}: {
  applications: ApplicationRead[];
  onInspect: (applicationId: string) => Promise<void>;
  onLoadMore?: () => void;
}) {
  return (
    <div className="grid gap-4 md:grid-cols-3 xl:grid-cols-6">
      {BOARD_COLUMNS.map((column) => {
        const columnItems = applications.filter((item) => item.status === column.status);
        return (
          <div
            key={column.status}
            className={`flex flex-col rounded-xl border border-zinc-800/80 border-t-2 ${column.accent} bg-[#111114] p-3`}
          >
            <div className="mb-3 flex items-center justify-between px-1">
              <span className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                {column.title}
              </span>
              <span className="rounded bg-zinc-900 px-1.5 py-0.5 font-mono text-[11px] text-zinc-400 tabular-nums">
                {columnItems.length}
              </span>
            </div>

            {columnItems.length === 0 ? (
              <div className="rounded-lg border border-dashed border-zinc-800/80 py-6 text-center text-[11px] text-zinc-600">
                Empty
              </div>
            ) : (
              <VirtualList
                items={columnItems}
                itemHeight={104}
                viewportHeight={520}
                getKey={(item) => item.id}
                onEndReached={onLoadMore}
                renderItem={(application) => (
                  <div className="pb-2">
                    <button
                      type="button"
                      onClick={() => void onInspect(application.id)}
                      className="h-[96px] w-full rounded-lg border border-zinc-800/80 bg-zinc-950/70 p-3 text-left transition hover:border-zinc-600 hover:bg-zinc-900/80"
                    >
                      <div className="line-clamp-2 text-xs font-medium text-white">
                        {application.job?.title ?? "Untitled Role"}
                      </div>
                      <div className="mt-1 truncate text-[11px] text-zinc-400">
                        {application.job?.company ?? "Unknown"}
                      </div>
                      <div className="mt-2 flex items-center justify-between text-[10px]">
                        <div className="flex items-center gap-1">
                          <span className="rounded bg-zinc-900 px-1.5 py-0.5 font-mono text-zinc-400">
                            {application.apply_method}
                          </span>
                          {application.submit_attempted &&
                            application.status !== PIPELINE_STATUS.SUBMITTED && (
                              <span className="rounded bg-orange-500/20 px-1.5 py-0.5 font-medium text-orange-300">
                                Unverified
                              </span>
                            )}
                          {application.status === PIPELINE_STATUS.SUBMITTED &&
                            application.prepared_answers.some(
                              (item) =>
                                item.key === "submission_mode" &&
                                item.value === "simulated_dev_mode"
                            ) && (
                              <span className="rounded bg-amber-500/20 px-1.5 py-0.5 font-medium text-amber-300">
                                Simulated
                              </span>
                            )}
                        </div>
                        {application.match_score !== null && (
                          <span className="font-mono font-semibold text-sky-400 tabular-nums">
                            {Math.round(application.match_score * 100)}%
                          </span>
                        )}
                      </div>
                    </button>
                  </div>
                )}
              />
            )}
          </div>
        );
      })}
    </div>
  );
}
