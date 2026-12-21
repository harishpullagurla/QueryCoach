import { AlertTriangle, CheckCircle2, Layers } from "lucide-react";

import { Badge } from "./ui/Primitives";

interface RawPlanNode {
  "Node Type": string;
  "Relation Name"?: string;
  "Index Name"?: string;
  "Total Cost"?: number;
  "Plan Rows"?: number;
  "Actual Rows"?: number;
  "Actual Total Time"?: number;
  "Actual Loops"?: number;
  "Filter"?: string;
  "Index Cond"?: string;
  "Recheck Cond"?: string;
  "Sort Key"?: string[];
  "Sort Method"?: string;
  "Sort Space Type"?: string;
  "Hash Batches"?: number;
  "Heap Fetches"?: number;
  Plans?: RawPlanNode[];
}

function renderNode(node: RawPlanNode, key: string, mode: "baseline" | "actual") {
  const isSeq = node["Node Type"] === "Seq Scan";
  const isIdx = node["Node Type"].includes("Index");
  const isDisk = node["Sort Space Type"] === "Disk" || (node["Hash Batches"] ?? 1) > 1;
  const cls =
    mode === "baseline" && (isSeq || isDisk)
      ? "qc-plan-node warn"
      : mode === "actual" && isIdx
        ? "qc-plan-node good"
        : "qc-plan-node";

  return (
    <div key={key} className={cls}>
      <div className="qc-plan-head">
        {mode === "baseline" && (isSeq || isDisk) ? (
          <AlertTriangle size={13} color="#EF4444" />
        ) : mode === "actual" && isIdx ? (
          <CheckCircle2 size={13} color="#10B981" />
        ) : (
          <Layers size={13} color="#64748B" />
        )}
        <strong style={{ color: "var(--text)" }}>{node["Node Type"]}</strong>
        {node["Relation Name"] && (
          <span className="mono" style={{ color: "var(--text-muted)", fontSize: 12 }}>
            on {node["Relation Name"]}
          </span>
        )}
        {node["Index Name"] && (
          <Badge tone="success" preserveCase>
            <span className="mono" style={{ fontSize: 11, wordBreak: "break-all" }}>
              {node["Index Name"]}
            </span>
          </Badge>
        )}
        <Badge tone="neutral" preserveCase>
          <span className="mono">cost {(node["Total Cost"] ?? 0).toFixed(1)}</span>
        </Badge>
        <Badge tone="neutral" preserveCase>
          <span className="mono">est {Math.round(node["Plan Rows"] ?? 0).toLocaleString()}</span>
        </Badge>
        {node["Actual Total Time"] !== undefined && (
          <Badge tone="indigo" preserveCase>
            <span className="mono">{node["Actual Total Time"].toFixed(2)} ms</span>
          </Badge>
        )}
        {node["Sort Space Type"] === "Disk" && <Badge tone="danger">Disk spill</Badge>}
        {(node["Hash Batches"] ?? 1) > 1 && (
          <Badge tone="warning">{node["Hash Batches"]} hash batches</Badge>
        )}
      </div>

      {node["Filter"] && <div className="qc-plan-detail">Filter: {node["Filter"]}</div>}
      {node["Index Cond"] && (
        <div className="qc-plan-detail" style={{ color: "var(--success-text)" }}>
          Index Cond: {node["Index Cond"]}
        </div>
      )}
      {node["Recheck Cond"] && (
        <div className="qc-plan-detail">Recheck Cond: {node["Recheck Cond"]}</div>
      )}
      {node["Sort Key"] && (
        <div className="qc-plan-detail">
          Sort Key: {node["Sort Key"].join(", ")}
          {node["Sort Method"] ? ` (${node["Sort Method"]})` : ""}
        </div>
      )}
      {node["Heap Fetches"] !== undefined && node["Heap Fetches"] > 0 && (
        <div className="qc-plan-detail">
          Heap Fetches: {node["Heap Fetches"].toLocaleString()}
        </div>
      )}

      {node.Plans?.map((child, idx) => renderNode(child, `${key}.${idx}`, mode))}
    </div>
  );
}

export function PlanTree({
  planJson,
  mode = "baseline",
}: {
  planJson: Record<string, unknown>;
  mode?: "baseline" | "actual";
}) {
  const root = (planJson.Plan ?? planJson) as RawPlanNode;
  return <div>{renderNode(root, "0", mode)}</div>;
}
