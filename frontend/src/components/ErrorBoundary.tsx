import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, RefreshCw } from "lucide-react";

import { Button, Card } from "./ui/Primitives";

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { hasError: false, message: "" };

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, message: error.message || "Unexpected rendering error." };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Error details remain displayed cleanly in the fallback UI.
  }

  render(): ReactNode {
    if (!this.state.hasError) return this.props.children;
    return (
      <div style={{ maxWidth: 560, margin: "12vh auto", padding: "0 20px" }}>
        <Card>
          <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
            <div className="qc-metric-icon warning" style={{ flexShrink: 0 }}>
              <AlertTriangle size={18} />
            </div>
            <div>
              <h1 style={{ margin: "0 0 6px", fontSize: 18, fontWeight: 700 }}>
                Something went wrong
              </h1>
              <p style={{ margin: "0 0 14px", fontSize: 13.5, color: "var(--text-muted)" }}>
                {this.state.message}
              </p>
              <div style={{ display: "flex", gap: 8 }}>
                <Button variant="primary" onClick={() => window.location.reload()}>
                  <RefreshCw size={14} /> Reload App
                </Button>
                <Button
                  variant="secondary"
                  onClick={() => {
                    window.location.href = "/";
                  }}
                >
                  Go to Overview
                </Button>
              </div>
            </div>
          </div>
        </Card>
      </div>
    );
  }
}
