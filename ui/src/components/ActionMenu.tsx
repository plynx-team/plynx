import { Fragment, useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { FeatherIcon } from "./FeatherIcon";

export interface MenuAction {
  label: string;
  select: () => void;
  disabled?: boolean;
  checked?: boolean;
  separatorAfter?: boolean;
}

export interface MenuAnchor {
  x: number;
  y: number;
  trigger: HTMLElement | SVGElement;
}

export function prefersNativeContextMenu(event: MouseEvent | KeyboardEvent): boolean {
  if (!(event.target instanceof Element) ||
      event.target.closest("input, textarea, select, [contenteditable]:not([contenteditable=false]), pre, code")) {
    return true;
  }
  if (!("clientX" in event)) return false;
  const selection = window.getSelection();
  return Boolean(selection && !selection.isCollapsed && Array.from(selection.getRangeAt(0).getClientRects()).some(
    ({ left, right, top, bottom }) =>
      event.clientX >= left && event.clientX <= right && event.clientY >= top && event.clientY <= bottom,
  ));
}

export function clipboardAction(label: string, value: string, onError: (message: string) => void): MenuAction {
  return {
    label,
    select: async () => {
      try {
        await navigator.clipboard.writeText(value);
      } catch {
        onError("Could not copy to the clipboard.");
      }
    },
  };
}

export function RowActionMenu({ label, buttonLabel, actions, children, className, onOpenChange }: {
  label: string;
  buttonLabel: string;
  actions: MenuAction[];
  children: ReactNode;
  className: string;
  onOpenChange?: (open: boolean) => void;
}) {
  const trigger = useRef<HTMLButtonElement>(null);
  const [anchor, setAnchor] = useState<MenuAnchor>();
  function open(position?: { x: number; y: number }) {
    if (!trigger.current) return;
    const rect = trigger.current.getBoundingClientRect();
    setAnchor({ ...(position ?? { x: rect.left, y: rect.bottom }), trigger: trigger.current });
    onOpenChange?.(true);
  }
  return (
    <div className={className}
      onContextMenu={event => {
        if (prefersNativeContextMenu(event)) return;
        event.preventDefault();
        event.stopPropagation();
        open({ x: event.clientX, y: event.clientY });
      }}
      onKeyDown={event => {
        if (event.key !== "ContextMenu" && !(event.shiftKey && event.key === "F10")) return;
        if (prefersNativeContextMenu(event)) return;
        event.preventDefault();
        event.stopPropagation();
        open();
      }}>
      {children}
      <button type="button" ref={trigger} className="graph-menu-button row-menu-button"
        aria-label={buttonLabel} title={buttonLabel} aria-haspopup="menu" aria-expanded={Boolean(anchor)}
        onClick={() => open()}>
        <FeatherIcon name="more-horizontal" size={14} />
      </button>
      {anchor && actions.length > 0 && <ActionMenu anchor={anchor} label={label} actions={actions}
        onClose={() => { setAnchor(undefined); onOpenChange?.(false); }} />}
    </div>
  );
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
      {actions.map(({ label, select, disabled, checked, separatorAfter }) => (
        <Fragment key={label}>
          <button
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
          {separatorAfter && <hr className="action-menu-separator" />}
        </Fragment>
      ))}
    </div>,
    document.body,
  );
}
