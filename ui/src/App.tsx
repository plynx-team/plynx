import type { ReactNode } from "react";
import { matchRoute, RouterProvider, useRouter } from "./router/Router";
import { ThemeProvider } from "./theme";
import { Navbar } from "./components/Navbar";
import { RunList } from "./components/RunList";
import { WorkflowPicker } from "./components/WorkflowPicker";
import { RunDetail } from "./components/RunDetail";
import { RunInputsForm } from "./components/RunInputsForm";
import { WorkflowEditor } from "./graph/WorkflowEditor";

function AppShell() {
  const { currentPath } = useRouter();

  const editorMatch = matchRoute("/editor/:path*", currentPath);

  let content: ReactNode;
  if (editorMatch.matched && editorMatch.params.path) {
    content = <WorkflowEditor workflowPath={editorMatch.params.path} />;
  } else {
    const runMatch = matchRoute("/runs/:id", currentPath);
    if (runMatch.matched && runMatch.params.id) {
      content = <RunDetail key={runMatch.params.id} runId={runMatch.params.id} />;
    } else {
      const workflowMatch = matchRoute("/workflows/:path*", currentPath);
      if (workflowMatch.matched && workflowMatch.params.path) {
        content = <RunInputsForm workflowPath={workflowMatch.params.path} />;
      } else if (currentPath === "/runs") {
        content = <RunList />;
      } else {
        content = <WorkflowPicker />;
      }
    }
  }

  return (
    <div className="App">
      <Navbar />
      <main className="Content">{content}</main>
    </div>
  );
}

export function App() {
  return (
    <ThemeProvider>
      <RouterProvider>
        <AppShell />
      </RouterProvider>
    </ThemeProvider>
  );
}
