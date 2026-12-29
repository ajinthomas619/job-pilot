"use client";

import { type ReactNode, useMemo, useState } from "react";

export function VirtualList<T>({
  items,
  itemHeight,
  viewportHeight,
  overscan = 6,
  getKey,
  renderItem,
  onEndReached,
}: {
  items: T[];
  itemHeight: number;
  viewportHeight: number;
  overscan?: number;
  getKey: (item: T) => string;
  renderItem: (item: T) => ReactNode;
  onEndReached?: () => void;
}) {
  const [scrollTop, setScrollTop] = useState<number>(0);

  const { startIndex, visibleItems, offsetY, totalHeight } = useMemo(() => {
    const total = items.length * itemHeight;
    const start = Math.max(0, Math.floor(scrollTop / itemHeight) - overscan);
    const visibleCount = Math.ceil(viewportHeight / itemHeight) + overscan * 2;
    const end = Math.min(items.length, start + visibleCount);
    return {
      startIndex: start,
      visibleItems: items.slice(start, end),
      offsetY: start * itemHeight,
      totalHeight: total,
    };
  }, [items, itemHeight, viewportHeight, overscan, scrollTop]);

  return (
    <div
      style={{ height: Math.min(viewportHeight, Math.max(itemHeight, totalHeight)) }}
      className="overflow-y-auto"
      onScroll={(event) => {
        const target = event.currentTarget;
        setScrollTop(target.scrollTop);
        if (
          onEndReached &&
          target.scrollTop + target.clientHeight >= target.scrollHeight - itemHeight * 2
        ) {
          onEndReached();
        }
      }}
    >
      <div style={{ height: totalHeight, position: "relative" }}>
        <div
          style={{
            transform: `translateY(${offsetY}px)`,
            position: "absolute",
            insetInline: 0,
            top: 0,
          }}
        >
          {visibleItems.map((item, idx) => (
            <div key={getKey(item) || `${startIndex + idx}`} style={{ height: itemHeight }}>
              {renderItem(item)}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
