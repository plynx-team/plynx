import { useLayoutEffect, useRef } from "react";
import { createPortal } from "react-dom";

export interface MenuAction {
  label: string;
  select: () => void;
  disabled?: boolean;
  checked?: boolean;
}

export interface MenuAnchor {
  x: number;
  y: number;
  trigger: HTMLElement | SVGElement;
}

export function ActionMenu({
  anchor, label, actions, onClose, fallback,
}: {
  anchor: MenuAnchor;
  label: string;
  actions: MenuAction[];
  onClose: (outsidePointer?: PointerEvent) => void;
  fallback?: HTMLElement | null;
}) {
  const ref = useRef<HTMLDivElement>(null);

  function restoreFocus() {
    if (anchor.trigger.isConnected) anchor.trigger.focus({ preventScroll: true });
    requestAnimationFrame(() => {
      if (document.activeElement === document.body) {
        (anchor.trigger.isConnected ? anchor.trigger : fallback)?.focus({ preventScroll: true });
      }
    });
  }

  useLayoutEffect(() => {
    const menu = ref.current;
    if (!menu) return;
    function position() {
      if (!menu) return;
      menu.style.left = `${Math.max(8, Math.min(anchor.x, window.innerWidth - menu.offsetWidth - 8))}px`;
      menu.style.top = `${Math.max(8, Math.min(anchor.y, window.innerHeight - menu.offsetHeight - 8))}px`;
    }
    position();
    (menu.querySelector<HTMLElement>("button:not(:disabled)") ?? menu).focus();
    window.addEventListener("resize", position);
    return () => window.removeEventListener("resize", position);
  }, [anchor]);

  useLayoutEffect(() => {
    function dismissOutside(event: PointerEvent) {
      if (event.target instanceof Node && !ref.current?.contains(event.target)) {
        restoreFocus();
        onClose(event);
      }
    }
    document.addEventListener("pointerdown", dismissOutside, true);
    return () => document.removeEventListener("pointerdown", dismissOutside, true);
  });

  return createPortal(
    <div
      ref={ref}
      role="menu"
      tabIndex={-1}
      aria-label={label}
      className="action-menu"
      onContextMenu={(event) => event.preventDefault()}
      onKeyDown={(event) => {
        event.stopPropagation();
        if (event.key === "Escape" || event.key === "Tab") {
          if (event.key === "Escape") event.preventDefault();
          restoreFocus();
          onClose();
          return;
        }
        if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        const items = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>("button:not(:disabled)"));
        if (!items.length) return;
        const index = items.findIndex((item) => item === document.activeElement);
        const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1
          : (index + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
        items[next].focus();
      }}
    >
      {actions.map(({ label, select, disabled, checked }) => (
        <button
          key={label}
          type="button"
          role={checked === undefined ? "menuitem" : "menuitemcheckbox"}
          aria-checked={checked}
          tabIndex={-1}
          disabled={disabled}
          onClick={() => {
            restoreFocus();
            onClose();
            select();
          }}
        >
          <span aria-hidden="true">{checked ? "✓" : ""}</span>
          {label}
        </button>
      ))}
    </div>,
    document.body,
  );
}
