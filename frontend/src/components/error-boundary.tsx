import { Component, type ErrorInfo, type ReactNode } from "react";
import { Button } from "@/components/ui/button";

/**
 * Last line of defence: a render error anywhere below would otherwise unmount
 * the whole tree and leave a blank window (#53), with no way back but a
 * restart. Shows what happened and a Reload instead. The upload draft is saved
 * on the backend, so a reload doesn't lose the form.
 */
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Stays on this machine: the desktop app sends nothing anywhere.
    console.error("Render error", error, info.componentStack);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="flex h-screen w-screen flex-col items-center justify-center gap-3 px-6 text-center text-sm">
        <p className="font-medium text-zinc-200">Something went wrong on this screen.</p>
        <p className="max-w-sm text-zinc-500">Reload to pick up where you left off.</p>
        <Button size="sm" onClick={() => window.location.reload()}>
          Reload
        </Button>
      </div>
    );
  }
}
