import type { ButtonHTMLAttributes, ReactNode } from "react";
import type { LucideIcon } from "lucide-react";

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";

export function Button({
  variant = "secondary",
  size = "md",
  className = "",
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
  size?: "sm" | "md" | "icon";
}) {
  const vCls =
    variant === "primary"
      ? "qc-btn-primary"
      : variant === "ghost"
        ? "qc-btn-ghost"
        : variant === "danger"
          ? "qc-btn-danger"
          : "";
  const sCls = size === "sm" ? "qc-btn-sm" : size === "icon" ? "qc-btn-icon" : "";
  return (
    <button className={`qc-btn ${vCls} ${sCls} ${className}`.trim()} {...props}>
      {children}
    </button>
  );
}

export type BadgeTone = "success" | "warning" | "danger" | "indigo" | "cyan" | "neutral";

export function Badge({
  tone = "neutral",
  preserveCase = false,
  children,
}: {
  tone?: BadgeTone;
  preserveCase?: boolean;
  children: ReactNode;
}) {
  return (
    <span
      className={`qc-badge qc-badge-${tone}`}
      style={preserveCase ? { textTransform: "none" } : undefined}
    >
      {children}
    </span>
  );
}

export function DataTag({ kind, label }: { kind: "estimated" | "measured"; label?: string }) {
  return (
    <span className={`qc-tag ${kind === "estimated" ? "qc-tag-est" : "qc-tag-meas"}`}>
      {label ?? (kind === "estimated" ? "Estimated" : "Measured")}
    </span>
  );
}

export function Card({
  children,
  interactive = false,
  className = "",
}: {
  children: ReactNode;
  interactive?: boolean;
  className?: string;
}) {
  return (
    <div className={`qc-card ${interactive ? "qc-card-interactive" : ""} ${className}`.trim()}>
      {children}
    </div>
  );
}

export function CardHeader({
  title,
  subtitle,
  action,
}: {
  title: ReactNode;
  subtitle?: string;
  action?: ReactNode;
}) {
  return (
    <div className="qc-card-header">
      <div>
        <h3 className="qc-card-title">{title}</h3>
        {subtitle && <p className="qc-card-subtitle">{subtitle}</p>}
      </div>
      {action}
    </div>
  );
}

export function MetricCard({
  label,
  value,
  foot,
  icon: Icon,
  tone = "indigo",
}: {
  label: string;
  value: string | number;
  foot?: string;
  icon: LucideIcon;
  tone?: "indigo" | "cyan" | "success" | "warning";
}) {
  return (
    <div className="qc-metric">
      <div className="qc-metric-top">
        <span>{label}</span>
        <span className={`qc-metric-icon ${tone}`}>
          <Icon size={16} />
        </span>
      </div>
      <div className="qc-metric-val">{value}</div>
      {foot && <div className="qc-metric-foot">{foot}</div>}
    </div>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
}: {
  icon: LucideIcon;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="qc-empty">
      <div className="qc-empty-icon">
        <Icon size={22} />
      </div>
      <h3 className="qc-empty-title">{title}</h3>
      <p className="qc-empty-desc">{description}</p>
      {action}
    </div>
  );
}

export function Skeleton({ height = 16, width = "100%" }: { height?: number; width?: string | number }) {
  return <div className="qc-skeleton" style={{ height, width }} aria-hidden="true" />;
}
