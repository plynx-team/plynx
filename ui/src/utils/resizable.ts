import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";

export const PROPERTIES_WIDTH_STORAGE_KEY = "plynx:ui:propertiesWidth";
export const DEFAULT_PROPERTIES_WIDTH = 340;
export const MIN_PROPERTIES_WIDTH = 280;

export const LOGS_HEIGHT_STORAGE_KEY = "plynx:ui:logsHeight";
export const DEFAULT_LOGS_HEIGHT = 192;
export const MIN_LOGS_HEIGHT = 96;

export const PREVIEW_MODAL_BOUNDS_STORAGE_KEY = "plynx:ui:previewModalBounds";
export const WIDGET_MODAL_BOUNDS_STORAGE_KEY = "plynx:ui:widgetModalBounds";
export const RUN_MODAL_BOUNDS_STORAGE_KEY = "plynx:ui:runModalBounds";
export const MIN_MODAL_WIDTH = 420;
export const MIN_MODAL_HEIGHT = 280;

const RESIZABLE_SYNC_EVENT = "plynx:resizable-sync";

interface ResizableSyncDetail {
  key: string;
  rawValue: string;
}

export function clampSize(value: number, min: number, max: number): number {
  const effectiveMax = Math.max(min, max);
  return Math.min(effectiveMax, Math.max(min, Math.round(value)));
}

export function getMaxPropertiesWidth(): number {
  const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
  return Math.min(720, Math.floor(vw * 0.45));
}

export function getMaxLogsHeight(): number {
  const vh = typeof window !== "undefined" ? window.innerHeight : 800;
  return Math.floor(vh * 0.6);
}

export function getMaxModalWidth(): number {
  const vw = typeof window !== "undefined" ? window.innerWidth : 1280;
  return Math.max(MIN_MODAL_WIDTH, vw - 32);
}

export function getMaxModalHeight(): number {
  const vh = typeof window !== "undefined" ? window.innerHeight : 800;
  return Math.max(MIN_MODAL_HEIGHT, vh - 32);
}

function safeReadStorage(key: string): string | null {
  try {
    if (typeof window === "undefined" || !window.localStorage) return null;
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function safeWriteStorage(key: string, rawValue: string): void {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem(key, rawValue);
    }
  } catch {
    // Ignore storage errors in private or sandboxed browser modes
  }
  try {
    if (typeof window !== "undefined") {
      window.dispatchEvent(
        new CustomEvent<ResizableSyncDetail>(RESIZABLE_SYNC_EVENT, {
          detail: { key, rawValue },
        }),
      );
    }
  } catch {
    // Ignore synthetic event errors
  }
}

export interface UseResizableSizeOptions {
  storageKey: string;
  defaultSize: number;
  minSize: number;
  getMaxSize: () => number;
  axis: "horizontal" | "vertical";
  /** Invert pointer delta (true for right-docked left-edge and bottom-docked top-edge sashes). */
  invert?: boolean;
  disabled?: boolean;
}

export interface UseResizableSizeResult {
  size: number;
  maxSize: number;
  isDragging: boolean;
  onPointerDown: (event: ReactPointerEvent<HTMLElement>) => void;
  resetSize: () => void;
}

export function useResizableSize({
  storageKey,
  defaultSize,
  minSize,
  getMaxSize,
  axis,
  invert = false,
  disabled = false,
}: UseResizableSizeOptions): UseResizableSizeResult {
  const getMaxRef = useRef(getMaxSize);
  getMaxRef.current = getMaxSize;

  const readInitial = useCallback((): number => {
    const max = getMaxRef.current();
    const raw = safeReadStorage(storageKey);
    if (raw !== null && raw.trim() !== "") {
      const parsed = Number(raw);
      if (Number.isFinite(parsed)) {
        return clampSize(parsed, minSize, max);
      }
    }
    return clampSize(defaultSize, minSize, max);
  }, [storageKey, defaultSize, minSize]);

  const [size, setSize] = useState<number>(readInitial);
  const [maxSize, setMaxSize] = useState<number>(() =>
    Math.max(minSize, getMaxRef.current()),
  );
  const [isDragging, setIsDragging] = useState<boolean>(false);

  const sizeRef = useRef<number>(size);
  sizeRef.current = size;
  const cleanupDragRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    return () => {
      cleanupDragRef.current?.();
      cleanupDragRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;

    const handleResize = () => {
      const nextMax = Math.max(minSize, getMaxRef.current());
      setMaxSize(nextMax);
      setSize((prev) => clampSize(prev, minSize, nextMax));
    };

    const handleSync = (event: Event) => {
      const detail = (event as CustomEvent<ResizableSyncDetail>).detail;
      if (!detail || detail.key !== storageKey) return;
      const parsed = Number(detail.rawValue);
      if (!Number.isFinite(parsed)) return;
      const next = clampSize(parsed, minSize, getMaxRef.current());
      setSize(next);
    };

    const handleStorage = (event: StorageEvent) => {
      if (event.key !== storageKey || event.newValue === null) return;
      const parsed = Number(event.newValue);
      if (!Number.isFinite(parsed)) return;
      const next = clampSize(parsed, minSize, getMaxRef.current());
      setSize(next);
    };

    window.addEventListener("resize", handleResize);
    window.addEventListener(RESIZABLE_SYNC_EVENT, handleSync);
    window.addEventListener("storage", handleStorage);
    return () => {
      window.removeEventListener("resize", handleResize);
      window.removeEventListener(RESIZABLE_SYNC_EVENT, handleSync);
      window.removeEventListener("storage", handleStorage);
    };
  }, [storageKey, minSize]);

  const onPointerDown = useCallback(
    (event: ReactPointerEvent<HTMLElement>) => {
      if (disabled) return;
      if (typeof event.button === "number" && event.button !== 0) return;

      event.preventDefault();
      event.stopPropagation();

      cleanupDragRef.current?.();

      const target = event.currentTarget;
      const pointerId = event.pointerId;
      try {
        target.setPointerCapture?.(pointerId);
      } catch {
        // Synthetic pointer events in tests may not have an active pointerId
      }

      const startCoord = axis === "horizontal" ? event.clientX : event.clientY;
      const startSize = sizeRef.current;
      const sign = invert ? -1 : 1;
      setIsDragging(true);

      const handleMove = (moveEvent: PointerEvent) => {
        const currentCoord =
          axis === "horizontal" ? moveEvent.clientX : moveEvent.clientY;
        const delta = (currentCoord - startCoord) * sign;
        const currentMax = getMaxRef.current();
        const next = clampSize(startSize + delta, minSize, currentMax);
        setMaxSize(Math.max(minSize, currentMax));
        setSize(next);
        safeWriteStorage(storageKey, String(next));
      };

      const cleanup = () => {
        window.removeEventListener("pointermove", handleMove);
        window.removeEventListener("pointerup", handleEnd);
        window.removeEventListener("pointercancel", handleEnd);
        try {
          target.releasePointerCapture?.(pointerId);
        } catch {
          // Ignore
        }
        cleanupDragRef.current = null;
        setIsDragging(false);
      };

      const handleEnd = () => {
        cleanup();
      };

      cleanupDragRef.current = cleanup;
      window.addEventListener("pointermove", handleMove);
      window.addEventListener("pointerup", handleEnd);
      window.addEventListener("pointercancel", handleEnd);
    },
    [axis, disabled, invert, minSize, storageKey],
  );

  const resetSize = useCallback(() => {
    if (disabled) return;
    const currentMax = getMaxRef.current();
    const next = clampSize(defaultSize, minSize, currentMax);
    setMaxSize(Math.max(minSize, currentMax));
    setSize(next);
    safeWriteStorage(storageKey, String(next));
  }, [defaultSize, disabled, minSize, storageKey]);

  return {
    size,
    maxSize,
    isDragging,
    onPointerDown,
    resetSize,
  };
}

export interface UseModalDismissOptions {
  isOpen: boolean;
  canDismiss?: boolean;
  onClose?: () => void;
  listenEscape?: boolean;
}

export interface UseModalDismissResult {
  onBackdropPointerDownCapture: (event: ReactPointerEvent<HTMLElement>) => void;
  onBackdropClick: (event: ReactMouseEvent<HTMLElement>) => void;
}

export function useModalDismiss({
  isOpen,
  canDismiss = true,
  onClose,
  listenEscape = true,
}: UseModalDismissOptions): UseModalDismissResult {
  const pointerDownOnBackdropRef = useRef<boolean>(false);

  useEffect(() => {
    pointerDownOnBackdropRef.current = false;
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen || !listenEscape) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      if (!canDismiss || !onClose) return;
      event.preventDefault();
      event.stopPropagation();
      onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, listenEscape, canDismiss, onClose]);

  const onBackdropPointerDownCapture = useCallback(
    (event: ReactPointerEvent<HTMLElement>) => {
      pointerDownOnBackdropRef.current = event.target === event.currentTarget;
    },
    [],
  );

  const onBackdropClick = useCallback(
    (event: ReactMouseEvent<HTMLElement>) => {
      const startedOnBackdrop = pointerDownOnBackdropRef.current;
      pointerDownOnBackdropRef.current = false;
      if (!startedOnBackdrop) return;
      if (event.target !== event.currentTarget) return;
      if (!canDismiss || !onClose) return;
      onClose();
    },
    [canDismiss, onClose],
  );

  return {
    onBackdropPointerDownCapture,
    onBackdropClick,
  };
}

export type ModalResizeDirection = "e" | "s" | "se";

export interface StoredModalBounds {
  width?: number;
  height?: number;
  maximized?: boolean;
}

export interface UseResizableModalOptions {
  storageKey: string;
  fallbackWidth?: number;
  fallbackHeight?: number;
}

export interface UseResizableModalResult {
  bounds: StoredModalBounds;
  maximized: boolean;
  isResizing: boolean;
  windowRef: React.RefObject<HTMLDivElement | null>;
  windowStyle: CSSProperties;
  toggleMaximized: () => void;
  startResize: (
    direction: ModalResizeDirection,
    event: ReactPointerEvent<HTMLElement>,
  ) => void;
  resetBounds: () => void;
}

function parseStoredModalBounds(raw: string | null): StoredModalBounds {
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object") return {};
    const result: StoredModalBounds = {};
    if (typeof parsed.width === "number" && Number.isFinite(parsed.width)) {
      result.width = clampSize(parsed.width, MIN_MODAL_WIDTH, getMaxModalWidth());
    }
    if (typeof parsed.height === "number" && Number.isFinite(parsed.height)) {
      result.height = clampSize(
        parsed.height,
        MIN_MODAL_HEIGHT,
        getMaxModalHeight(),
      );
    }
    if (typeof parsed.maximized === "boolean") {
      result.maximized = parsed.maximized;
    }
    return result;
  } catch {
    return {};
  }
}

export function useResizableModal({
  storageKey,
  fallbackWidth = 672,
  fallbackHeight = 480,
}: UseResizableModalOptions): UseResizableModalResult {
  const [bounds, setBounds] = useState<StoredModalBounds>(() =>
    parseStoredModalBounds(safeReadStorage(storageKey)),
  );
  const [isResizing, setIsResizing] = useState<boolean>(false);
  const windowRef = useRef<HTMLDivElement | null>(null);
  const boundsRef = useRef<StoredModalBounds>(bounds);
  boundsRef.current = bounds;
  const cleanupDragRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    return () => {
      cleanupDragRef.current?.();
      cleanupDragRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const handleResize = () => {
      setBounds((prev) => {
        const nextWidth =
          prev.width !== undefined
            ? clampSize(prev.width, MIN_MODAL_WIDTH, getMaxModalWidth())
            : undefined;
        const nextHeight =
          prev.height !== undefined
            ? clampSize(prev.height, MIN_MODAL_HEIGHT, getMaxModalHeight())
            : undefined;
        if (nextWidth === prev.width && nextHeight === prev.height) return prev;
        return { ...prev, width: nextWidth, height: nextHeight };
      });
    };
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, []);

  const persist = useCallback(
    (next: StoredModalBounds) => {
      boundsRef.current = next;
      setBounds(next);
      safeWriteStorage(storageKey, JSON.stringify(next));
    },
    [storageKey],
  );

  const toggleMaximized = useCallback(() => {
    const prev = boundsRef.current;
    persist({
      ...prev,
      maximized: !prev.maximized,
    });
  }, [persist]);

  const resetBounds = useCallback(() => {
    persist({});
  }, [persist]);

  const startResize = useCallback(
    (direction: ModalResizeDirection, event: ReactPointerEvent<HTMLElement>) => {
      if (boundsRef.current.maximized) return;
      if (typeof event.button === "number" && event.button !== 0) return;

      event.preventDefault();
      event.stopPropagation();

      cleanupDragRef.current?.();

      const target = event.currentTarget;
      const pointerId = event.pointerId;
      try {
        target.setPointerCapture?.(pointerId);
      } catch {
        // Ignore in synthetic test environments
      }

      const rect = windowRef.current?.getBoundingClientRect();
      const startWidth =
        boundsRef.current.width ??
        (rect && rect.width > 0
          ? rect.width
          : clampSize(fallbackWidth, MIN_MODAL_WIDTH, getMaxModalWidth()));
      const startHeight =
        boundsRef.current.height ??
        (rect && rect.height > 0
          ? rect.height
          : clampSize(fallbackHeight, MIN_MODAL_HEIGHT, getMaxModalHeight()));

      const startX = event.clientX;
      const startY = event.clientY;
      const resizeW = direction === "e" || direction === "se";
      const resizeH = direction === "s" || direction === "se";
      setIsResizing(true);

      const handleMove = (moveEvent: PointerEvent) => {
        const dx = moveEvent.clientX - startX;
        const dy = moveEvent.clientY - startY;
        const prev = boundsRef.current;
        const next: StoredModalBounds = {
          ...prev,
          maximized: false,
          width: resizeW
            ? clampSize(startWidth + dx, MIN_MODAL_WIDTH, getMaxModalWidth())
            : prev.width,
          height: resizeH
            ? clampSize(startHeight + dy, MIN_MODAL_HEIGHT, getMaxModalHeight())
            : prev.height,
        };
        persist(next);
      };

      const cleanup = () => {
        window.removeEventListener("pointermove", handleMove);
        window.removeEventListener("pointerup", handleEnd);
        window.removeEventListener("pointercancel", handleEnd);
        try {
          target.releasePointerCapture?.(pointerId);
        } catch {
          // Ignore
        }
        cleanupDragRef.current = null;
        setIsResizing(false);
      };

      const handleEnd = () => {
        cleanup();
      };

      cleanupDragRef.current = cleanup;
      window.addEventListener("pointermove", handleMove);
      window.addEventListener("pointerup", handleEnd);
      window.addEventListener("pointercancel", handleEnd);
    },
    [fallbackHeight, fallbackWidth, persist],
  );

  const maximized = Boolean(bounds.maximized);

  const windowStyle = useMemo<CSSProperties>(() => {
    if (maximized) {
      return {
        width: "calc(100vw - 2rem)",
        maxWidth: "calc(100vw - 2rem)",
        height: "calc(100vh - 2rem)",
        maxHeight: "calc(100vh - 2rem)",
      };
    }
    const style: CSSProperties = {};
    if (bounds.width !== undefined) {
      style.width = `${bounds.width}px`;
      style.maxWidth = "calc(100vw - 2rem)";
    }
    if (bounds.height !== undefined) {
      style.height = `${bounds.height}px`;
      style.maxHeight = "calc(100vh - 2rem)";
    }
    return style;
  }, [bounds.height, bounds.width, maximized]);

  return {
    bounds,
    maximized,
    isResizing,
    windowRef,
    windowStyle,
    toggleMaximized,
    startResize,
    resetBounds,
  };
}
