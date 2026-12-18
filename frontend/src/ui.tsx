import { Component, useEffect, useId, useRef } from "react";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { ApiError } from "./api/client";

const paths: Record<string, ReactNode> = {
  snow: <><path d="M12 2v20M3.34 7l17.32 10M3.34 17 20.66 7"/><path d="m9 4 3 3 3-3m-6 16 3-3 3 3M4 10l4-1-1-4m13 9-4 1 1 4M4 14l4 1-1 4m13-9-4-1 1-4"/></>,
  grid: <><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></>,
  map: <path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3V6Zm6-3v15m6-12v15"/>,
  box: <path d="m12 3 9 5v8l-9 5-9-5V8l9-5Zm-9 5 9 5 9-5m-9 5v8M7.5 5.5l9 5"/>,
  home: <path d="m3 10 9-7 9 7v10h-6v-6H9v6H3V10Z"/>,
  people: <><circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2m2-15a3 3 0 0 1 0 6m4 9v-2a5 5 0 0 0-3-4"/></>,
  truck: <><path d="M3 5h12v12H3V5Zm12 4h4l3 4v4h-7"/><circle cx="7" cy="18" r="2"/><circle cx="18" cy="18" r="2"/></>,
  activity: <path d="M3 12h5l3-7 3 14 3-7h4"/>,
  history: <><path d="M3 12a9 9 0 1 1 3 7m-3-7V5m0 7h7m2-5v5l3 2"/></>,
  chart: <path d="M4 4v16h16M9 16v-4m5 4V7m5 9v-6"/>,
  refresh: <path d="M20 8a8 8 0 0 0-14-2L3 9m0-5v5h5m-4 7a8 8 0 0 0 14 2l3-3m0 5v-5h-5"/>,
  enter: <path d="M14 4h6v16h-6M3 12h12m-4-4 4 4-4 4"/>,
  menu: <path d="M4 6h16M4 12h16M4 18h16"/>,
  close: <path d="m6 6 12 12M18 6 6 18"/>,
  chevron: <path d="m9 6 6 6-6 6"/>,
  arrow: <path d="M4 12h15m-6-6 6 6-6 6"/>,
  shield: <><path d="M12 22s7-3 7-9V5l-7-3-7 3v8c0 6 7 9 7 9Z"/><path d="m9 12 2 2 4-4"/></>,
  pin: <><path d="M20 10c0 6-8 11-8 11S4 16 4 10a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/></>,
  pulse: <><circle cx="12" cy="12" r="9"/><path d="M12 8v4l2 2"/></>,
  alert: <path d="m12 4 9 16H3l9-16Zm0 6v4m0 3v.1"/>,
};

export function Icon({ name, size = 20 }: { name: string; size?: number }) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24"
    fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round">
    {paths[name]}
  </svg>;
}

export function Button({ children, variant = "secondary", ...props }: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "quiet";
}) {
  return <button {...props} type={props.type ?? "button"} className={"button " + variant}>{children}</button>;
}

export function label(status: string) {
  const text = status.replace(/[_-]+/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function statusTone(status: string) {
  if (["failed", "unavailable", "recovery_required", "offline", "route_paused"].includes(status)) return "danger";
  if (["pending", "running", "deferred", "degraded", "assigned"].includes(status)) return "warning";
  if (["active", "succeeded", "available", "online", "completed"].includes(status)) return "success";
  return "neutral";
}

export function Badge({ children, tone = "neutral" }: { children: ReactNode; tone?: string }) {
  return <span className={"badge " + tone}><span className="status-dot" />{children}</span>;
}

export function StatusBadge({ status }: { status: string }) {
  return <Badge tone={statusTone(status)}>{label(status)}</Badge>;
}

export function Card({ title, icon, extra, children }: {
  title: string; icon?: string; extra?: ReactNode; children: ReactNode;
}) {
  return <section className="card">
    <div className="card-heading">
      <h2>{icon && <Icon name={icon} size={18} />}{title}</h2>{extra}
    </div>
    {children}
  </section>;
}

export function Feedback({ title, children, icon = "box", busy = false }: {
  title: string; children?: ReactNode; icon?: string; busy?: boolean;
}) {
  return <div className="feedback" role={busy ? "status" : undefined} aria-busy={busy || undefined}>
    <span className="feedback-icon"><Icon name={icon} size={20} /></span>
    <div><strong>{title}</strong>{children && <div className="feedback-detail">{children}</div>}</div>
  </div>;
}

export function ErrorNotice({ error, retry, signIn }: {
  error: unknown; retry?: () => void; signIn?: () => void;
}) {
  const apiError = error instanceof ApiError ? error : undefined;
  return <div className="error-notice" role="alert">
    <Icon name="alert" />
    <div>
      <strong>{apiError?.status === 401 ? "Session required" : apiError?.status === 403 ? "Access restricted" : "Request unavailable"}</strong>
      <p>{apiError?.message ?? "The request could not be displayed. Try again."}</p>
      {apiError?.reference && <small>Reference {apiError.reference}</small>}
    </div>
    {apiError?.status === 401 && signIn ? <Button onClick={signIn}>Sign in</Button>
      : retry && apiError?.status !== 403 && <Button onClick={retry}>Retry</Button>}
  </div>;
}

export function DataTable({ caption, headers, rows }: {
  caption: string; headers: readonly string[]; rows: readonly { id: string; cells: ReactNode[] }[];
}) {
  if (!rows.length) return <Feedback title="No records returned">The API returned an empty list for this view.</Feedback>;
  return <div className="table-scroll" tabIndex={0} role="region" aria-label={caption}>
    <table>
      <caption className="visually-hidden">{caption}</caption>
      <thead><tr>{headers.map((header) => <th scope="col" key={header}>{header}</th>)}</tr></thead>
      <tbody>{rows.map(({ id, cells }) => <tr key={id}>
        {cells.map((cell, index) => index === 0
          ? <th key={headers[index]} scope="row">{cell}</th>
          : <td key={headers[index]}>{cell}</td>)}
      </tr>)}</tbody>
    </table>
  </div>;
}

export function Modal({ title, children, onDismiss, sheet = false }: {
  title: string; children: ReactNode; onDismiss: () => void; sheet?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useEffect(() => {
    const element = dialog.current;
    const previous = document.activeElement;
    element?.showModal();
    return () => {
      element?.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  }, []);
  return <dialog ref={dialog} className={sheet ? "sheet" : "dialog"} aria-labelledby={heading}
    onCancel={(event) => { event.preventDefault(); onDismiss(); }}>
    <div className="dialog-heading">
      <h2 id={heading}>{title}</h2>
      <Button variant="quiet" aria-label="Close dialog" onClick={onDismiss}><Icon name="close" /></Button>
    </div>
    {children}
  </dialog>;
}

export class RouteBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed
      ? <ErrorNotice error={undefined} retry={() => this.setState({ failed: false })} />
      : this.props.children;
  }
}
