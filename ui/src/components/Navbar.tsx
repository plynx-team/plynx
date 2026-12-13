import packageJson from "../../package.json";
import { Link, useRouter } from "../router/Router";
import { useTheme } from "../theme";
import { FeatherIcon } from "./FeatherIcon";

export function Navbar() {
  const { resolvedTheme, toggleTheme } = useTheme();
  const { currentPath } = useRouter();
  const nextThemeLabel = resolvedTheme === "night" ? "Day" : "Night";
  const toggleLabel = `Switch to ${nextThemeLabel} theme`;

  const isWorkflowsActive =
    currentPath === "/" ||
    currentPath.startsWith("/workflows") ||
    currentPath.startsWith("/editor");
  const isRunsActive = currentPath.startsWith("/runs");

  return (
    <header className="Header">
      <div className="header-left">
        <Link to="/workflows" className="logo">
          <img src="/logo.png" alt="PLynx" className="icon" />
          <span className="sr-only">PLynx</span>
        </Link>

        <nav className="Navigation" aria-label="Main navigation">
          <div className="NavigationItems">
            <span className="separator" />
            <Link
              to="/workflows"
              className={`Item ${isWorkflowsActive ? "active" : ""}`}
            >
              <FeatherIcon name="grid" size={14} />
              <span>Workflows</span>
            </Link>
            <span className="separator" />
            <Link
              to="/runs"
              className={`Item ${isRunsActive ? "active" : ""}`}
            >
              <FeatherIcon name="activity" size={14} />
              <span>Runs</span>
            </Link>
            <span className="separator" />
          </div>
        </nav>
      </div>

      <div className="flex items-center gap-3 pr-2 text-xs">
        <span
          className="font-mono text-[11px]"
          style={{ color: "var(--text-tertiary)" }}
        >
          v{packageJson.version}
        </span>
        <button
          type="button"
          className="theme-toggle"
          aria-label={toggleLabel}
          title={toggleLabel}
          onClick={toggleTheme}
        >
          <FeatherIcon name={resolvedTheme === "night" ? "sun" : "moon"} size={15} />
        </button>
      </div>
    </header>
  );
}
