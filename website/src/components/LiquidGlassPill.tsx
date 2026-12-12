import { useEffect, useLayoutEffect, useRef, useState } from "react";

export interface PillOption<T extends string> {
  value: T;
  label: string;
}

interface LiquidGlassPillProps<T extends string> {
  options: PillOption<T>[];
  value: T;
  onChange: (value: T) => void;
  ariaLabel: string;
  roleType?: "tablist" | "radiogroup";
  size?: "sm" | "md";
}

export function LiquidGlassPill<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  roleType = "tablist",
  size = "md",
}: LiquidGlassPillProps<T>) {
  const containerRef = useRef<HTMLDivElement>(null);
  const btnRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const [thumb, setThumb] = useState<{ left: number; width: number }>({ left: 4, width: 0 });

  const measure = () => {
    const activeEl = btnRefs.current[value];
    if (!activeEl) return;
    setThumb({
      left: activeEl.offsetLeft,
      width: activeEl.offsetWidth,
    });
  };

  useLayoutEffect(() => {
    measure();
  }, [value, options.length]);

  useEffect(() => {
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [value]);

  const itemRole = roleType === "tablist" ? "tab" : "radio";
  const padClass = size === "sm" ? "px-3.5 py-1.5 text-[14px]" : "px-5 py-2.5 text-[15px]";

  return (
    <div
      ref={containerRef}
      role={roleType}
      aria-label={ariaLabel}
      className="liquid-glass relative inline-flex items-center rounded-full p-1 select-none"
    >
      {thumb.width > 0 && (
        <span
          className="liquid-glass-thumb"
          aria-hidden="true"
          style={{
            width: `${thumb.width}px`,
            transform: `translateX(${thumb.left - 4}px)`,
          }}
        />
      )}
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            ref={(el) => {
              btnRefs.current[opt.value] = el;
            }}
            type="button"
            role={itemRole}
            aria-selected={roleType === "tablist" ? active : undefined}
            aria-checked={roleType === "radiogroup" ? active : undefined}
            onClick={() => onChange(opt.value)}
            className={`relative z-10 min-h-[36px] rounded-full font-medium whitespace-nowrap cursor-pointer transition-colors duration-150 ${padClass}`}
            style={{
              color: active ? "var(--ink)" : "var(--ink-secondary)",
            }}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}
