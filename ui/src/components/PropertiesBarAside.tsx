import type { HTMLAttributes, ReactNode } from "react";
import {
  DEFAULT_PROPERTIES_WIDTH,
  getMaxPropertiesWidth,
  MIN_PROPERTIES_WIDTH,
  PROPERTIES_WIDTH_STORAGE_KEY,
  useResizableSize,
} from "../utils/resizable";

export interface PropertiesBarAsideProps extends HTMLAttributes<HTMLElement> {
  inline?: boolean;
  children: ReactNode;
}

export function PropertiesBarAside({
  inline = false,
  className = "",
  style,
  children,
  ...rest
}: PropertiesBarAsideProps) {
  const { size, maxSize, isDragging, onPointerDown, resetSize } =
    useResizableSize({
      storageKey: PROPERTIES_WIDTH_STORAGE_KEY,
      defaultSize: DEFAULT_PROPERTIES_WIDTH,
      minSize: MIN_PROPERTIES_WIDTH,
      getMaxSize: getMaxPropertiesWidth,
      axis: "horizontal",
      invert: true,
      disabled: inline,
    });

  return (
    <aside
      {...rest}
      className={`PropertiesBar ${className}`.trim()}
      style={
        inline
          ? style
          : {
              width: `${size}px`,
              minWidth: `${size}px`,
              ...style,
            }
      }
    >
      {!inline && (
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize properties pane"
          aria-valuenow={size}
          aria-valuemin={MIN_PROPERTIES_WIDTH}
          aria-valuemax={maxSize}
          data-testid="properties-resize-handle"
          className={`pane-resize-handle-vertical ${isDragging ? "is-dragging" : ""}`.trim()}
          onPointerDown={onPointerDown}
          onDoubleClick={resetSize}
        />
      )}
      <div className="PropertiesBarScroll">{children}</div>
    </aside>
  );
}
