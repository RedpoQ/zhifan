import type { KeyboardEvent, ReactNode } from "react";

type TabItem<Key extends string> = { key: Key; label: string };

function tabId(scope: string, key: string) {
  return scope + "-tab-" + key;
}

function panelId(scope: string, key: string) {
  return scope + "-panel-" + key;
}

export function DemoTabs<Key extends string>({
  scope,
  label,
  items,
  selected,
  onSelect,
  className = "",
}: {
  scope: string;
  label: string;
  items: readonly TabItem<Key>[];
  selected: Key;
  onSelect: (key: Key) => void;
  className?: string;
}) {
  function onTabKey(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const last = items.length - 1;
    let next: number;

    switch (event.key) {
      case "ArrowRight":
        next = index === last ? 0 : index + 1;
        break;
      case "ArrowLeft":
        next = index === 0 ? last : index - 1;
        break;
      case "Home":
        next = 0;
        break;
      case "End":
        next = last;
        break;
      default:
        return;
    }

    event.preventDefault();
    onSelect(items[next].key);
    event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  }

  return (
    <div role="tablist" aria-label={label} className={className}>
      {items.map((item, index) => {
        const active = item.key === selected;
        return (
          <button
            key={item.key}
            id={tabId(scope, item.key)}
            type="button"
            role="tab"
            aria-selected={active}
            aria-controls={panelId(scope, item.key)}
            tabIndex={active ? 0 : -1}
            className="demo-tab"
            onClick={() => onSelect(item.key)}
            onKeyDown={(event) => onTabKey(event, index)}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}

export function DemoTabPanel({
  scope,
  tab,
  active,
  className,
  children,
}: {
  scope: string;
  tab: string;
  active: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div
      id={panelId(scope, tab)}
      role="tabpanel"
      aria-labelledby={tabId(scope, tab)}
      tabIndex={active ? 0 : undefined}
      hidden={!active}
      className={className}
    >
      {active ? children : null}
    </div>
  );
}
