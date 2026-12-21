import { Compass, Home } from "lucide-react";

import { Button, EmptyState } from "../components/ui/Primitives";

export function NotFoundPage({ onGoHome }: { onGoHome: () => void }) {
  return (
    <div style={{ maxWidth: 560, margin: "10vh auto" }}>
      <EmptyState
        icon={Compass}
        title="Page not found"
        description="The URL you requested doesn't match any QueryCoach view."
        action={
          <Button variant="primary" onClick={onGoHome}>
            <Home size={15} /> Back to Overview
          </Button>
        }
      />
    </div>
  );
}
