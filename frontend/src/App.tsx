import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import type { FormEvent } from "react";
import { createClient } from "./api/client";
import type { Api } from "./api/client";
import { useOnline, useResource } from "./hooks";
import { pageUrl, pages, readLocation, roleFromToken, visiblePages } from "./navigation";
import type { PageId, Role, Session } from "./navigation";
import { Workspace } from "./pages";
import { demoIdentities } from "./demoIdentities";
import type { DemoIdentity } from "./demoIdentities";
import { Badge, Button, Icon, Modal, RouteBoundary, label } from "./ui";

const descriptions: Record<PageId, string> = {
  command: "Coordinate winter relief across Delhi.",
  map: "Inspect the locations and routes used to coordinate deliveries.",
  inventory: "Review available, reserved, in-transit and delivered stock.",
  shelters: "Browse relief locations and their recorded coordinates.",
  volunteers: "Review volunteer availability and active deliveries.",
  plans: "Inspect current routes, plan versions and submitted operations.",
  disruptions: "Review operational disruptions and their replanning outcomes.",
  audit: "Trace changes to inventory and reservation records.",
  analytics: "Check current inventory reconciliation from the API.",
  oversight: "Monitor requests, fulfillment, volunteer activity and operational alerts.",
};

const getHash = () => window.location.hash;
function listenHash(update: () => void) {
  window.addEventListener("hashchange", update);
  return () => window.removeEventListener("hashchange", update);
}
const getReady = (api: Api, signal: AbortSignal) => api.request("GET /api/v1/ready", { signal });

function Brand() {
  return <a className="brand" href={pageUrl("command")} aria-label="WinterGrid home">
    <span className="brand-symbol"><Icon name="snow" size={24} /></span>
    <span>WinterGrid<small>Relief operations</small></span>
  </a>;
}

function Navigation({ role, current, onNavigate }: {
  role?: Role; current: string; onNavigate?: () => void;
}) {
  const visible = visiblePages(role);
  return <nav className="navigation" aria-label="Primary">
    {(["Operations", "Oversight"] as const).map((group) => {
      const links = visible.filter((page) => page.group === group);
      if (!links.length) return null;
      return <div className="nav-group" key={group}>
        <p>{group}</p>
        {links.map((page) => <a key={page.id} href={pageUrl(page.id)}
          aria-current={current === page.id ? "page" : undefined} onClick={onNavigate}>
          <Icon name={page.icon} size={18} /><span>{page.title}</span>
          {current === page.id && <Icon name="chevron" size={15} />}
        </a>)}
      </div>;
    })}
  </nav>;
}

function SidebarFooter() {
  return <div className="sidebar-footer">
    <div className="location"><span className="location-icon"><Icon name="pin" size={17} /></span>
      <span><strong>Delhi, India</strong><small>Winter relief workspace</small></span>
    </div>
    <p>Every blanket. Where it matters most.</p>
  </div>;
}

function DemoPersonas({ personas, onConnect }: { personas: DemoIdentity[]; onConnect: (session: Session) => void }) {
  const groups = (["coordinator", "shelter", "volunteer"] as const)
    .map((role) => ({ role, items: personas.filter((item) => item.role === role) }))
    .filter((group) => group.items.length);
  return <section className="demo-personas" aria-labelledby="demo-personas-title">
    <h3 id="demo-personas-title"><Icon name="people" size={17} />Demo personas</h3>
    <p className="muted">Synthetic local demo. Choose who you want to act as. No token is needed.</p>
    {groups.map((group) => <div className="persona-group" key={group.role} role="group" aria-label={label(group.role) + " personas"}>
      {group.items.map((item) => <button type="button" key={item.subject} className={"persona " + item.role}
        onClick={() => onConnect({ token: item.token, role: item.role, name: item.label })}>
        <Icon name={group.role === "coordinator" ? "grid" : group.role === "shelter" ? "home" : "truck"} size={16} />
        {item.label}
      </button>)}
    </div>)}
  </section>;
}

function SessionDialog({ onDismiss, onConnect }: { onDismiss: () => void; onConnect: (session: Session) => void }) {
  const [token, setToken] = useState("");
  const [role, setRole] = useState<Role>("coordinator");
  const [manual, setManual] = useState(demoIdentities.length === 0);
  const claim = roleFromToken(token.trim());
  function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (token.trim()) onConnect({ token: token.trim(), role: claim ?? role });
  }
  return <Modal title="Connect a session" onDismiss={onDismiss}>
    {demoIdentities.length > 0 && <DemoPersonas personas={demoIdentities} onConnect={onConnect} />}
    {!manual ? <button type="button" className="text-link manual-token" onClick={() => setManual(true)}>
      Use an access token instead</button> :
    <form className="dialog-form" onSubmit={connect}>
      <p className="muted" id="token-help">Use an access token issued by your identity provider or configured for this local API. The token is kept in memory for this tab.</p>
      <label htmlFor="access-token">API access token</label>
      <input id="access-token" type="password" autoComplete="off" required
        value={token} onChange={(event) => setToken(event.target.value)} aria-describedby="token-help" />
      <label htmlFor="view-role">Workspace view</label>
      <select id="view-role" value={claim ?? role} disabled={claim !== undefined}
        onChange={(event) => setRole(event.target.value as Role)} aria-describedby="role-help">
        <option value="coordinator">Coordinator</option><option value="shelter">Shelter</option>
        <option value="volunteer">Volunteer</option>
      </select>
      <p className="muted" id="role-help">The workspace view controls navigation. The API verifies access.</p>
      <div className="dialog-actions"><Button onClick={onDismiss}>Cancel</Button>
        <Button variant="primary" type="submit">Connect</Button></div>
    </form>}
  </Modal>;
}

export function App() {
  const [session, setSession] = useState<Session>();
  const [sessionRevision, setSessionRevision] = useState(0);
  const [dialog, setDialog] = useState<"sign-in" | "sign-out" | "menu">();
  const [refresh, setRefresh] = useState(0);
  const retry = useCallback(() => setRefresh((value) => value + 1), []);
  const title = useRef<HTMLHeadingElement>(null);
  const lastPage = useRef<string>(undefined);
  const online = useOnline();
  const api = useMemo(() => createClient(session?.token), [session?.token]);
  const publicApi = useMemo(() => createClient(), []);
  const ready = useResource(publicApi, getReady, online, refresh);
  const route = readLocation(useSyncExternalStore(listenHash, getHash, () => ""));
  const page = pages.find((item) => item.id === route.page);
  const accessible = page !== undefined && visiblePages(session?.role).some((item) => item.id === page.id);
  const heading = page?.title ?? "Page unavailable";

  useEffect(() => {
    document.title = heading + " | WinterGrid";
  }, [heading]);

  useEffect(() => {
    if (lastPage.current !== undefined && lastPage.current !== route.page) title.current?.focus();
    lastPage.current = route.page;
  }, [route.page]);

  useEffect(() => {
    if (dialog !== "menu") return;
    const size = window.matchMedia("(min-width: 961px)");
    const closeOnDesktop = () => { if (size.matches) setDialog(undefined); };
    size.addEventListener("change", closeOnDesktop);
    return () => size.removeEventListener("change", closeOnDesktop);
  }, [dialog]);

  const system = !online ? { tone: "danger", text: "Offline" }
    : ready.error ? { tone: "warning", text: "API unavailable" }
    : ready.data?.initialized ? { tone: "success", text: "API ready" }
    : ready.data ? { tone: "warning", text: "Setup required" }
    : { tone: "neutral", text: "Checking API…" };
  const signIn = () => setDialog("sign-in");
  const context = {
    api, online, refresh, authenticated: session !== undefined, role: session?.role,
    operationId: route.operation, signIn, retry,
  };

  function connect(value: Session) {
    setSession(value);
    setSessionRevision((revision) => revision + 1);
    setDialog(undefined);
    if (!visiblePages(value.role).some((item) => item.id === route.page)) {
      const home = value.role === "shelter" ? "shelters"
        : value.role === "volunteer" ? "volunteers" : "command";
      window.location.hash = pageUrl(home);
    }
  }

  return <div className="app-shell">
    <a className="skip-link" href="#main-content" onClick={(event) => {
      event.preventDefault();
      title.current?.focus();
    }}>Skip to main content</a>
    <aside className="sidebar">
      <Brand /><Navigation role={session?.role} current={route.page} /><SidebarFooter />
    </aside>
    <div className="app-content">
      <header className="topbar">
        <div className="topbar-left">
          <span className="mobile-menu"><Button variant="quiet" aria-label="Open navigation" aria-haspopup="dialog"
            onClick={() => setDialog("menu")}><Icon name="menu" /></Button></span>
          <span className="mobile-brand"><Icon name="snow" size={20} />WinterGrid</span>
          <div className="breadcrumbs"><span>{page?.group ?? "Workspace"}</span><Icon name="chevron" size={14} /><strong>{heading}</strong></div>
        </div>
        <div className="topbar-actions">
          <span role="status"><Badge tone={system.tone}>{system.text}</Badge></span>
          <Button onClick={() => setDialog(session ? "sign-out" : "sign-in")}>
            <Icon name={session ? "people" : "enter"} size={17} />
            {session ? session.name ?? label(session.role) : "Sign in"}
          </Button>
          <span className="visually-hidden" role="status">
            {session ? "Signed in as " + (session.name ?? label(session.role)) : "Signed out"}
          </span>
        </div>
      </header>
      <main id="main-content" className="main">
        <div className="page-heading">
          <div>
            <div className="page-context"><Icon name="pin" size={15} /> Delhi winter relief
              {ready.data?.initialized && online && <Badge>Synthetic demo</Badge>}
            </div>
            <h1 ref={title} tabIndex={-1}>{heading}</h1>
            <p className={page?.id === "command" ? "command-description" : undefined}>{page ? descriptions[page.id] : "Choose an available workspace to continue."}</p>
            {page?.id === "command" && <p className="mobile-tagline">Every blanket. Where it matters most.</p>}
          </div>
          <Button onClick={context.retry} disabled={!online}><Icon name="refresh" size={17} />Refresh</Button>
        </div>
        <RouteBoundary key={route.page + ":" + sessionRevision}>
          {accessible && page ? <Workspace id={page.id} context={context} /> : <section className="card card-body">
            <h2>{page ? "Workspace unavailable for this role" : "Workspace not found"}</h2>
            <a className="text-link" href={pageUrl(visiblePages(session?.role)[0].id)}>Open an available workspace <Icon name="arrow" size={16} /></a>
          </section>}
        </RouteBoundary>
      </main>
    </div>
    {dialog === "menu" && <Modal title="Navigation" sheet onDismiss={() => setDialog(undefined)}>
      <Navigation role={session?.role} current={route.page} onNavigate={() => {
        setDialog(undefined);
        window.requestAnimationFrame(() => title.current?.focus());
      }} /><SidebarFooter />
    </Modal>}
    {dialog === "sign-in" && <SessionDialog onConnect={connect} onDismiss={() => setDialog(undefined)} />}
    {dialog === "sign-out" && <Modal title="End this session?" onDismiss={() => setDialog(undefined)}>
      <p className="muted">The access token will be cleared from this tab.</p>
      <div className="dialog-actions"><Button onClick={() => setDialog(undefined)}>Cancel</Button>
        <Button variant="primary" onClick={() => {
          setSession(undefined);
          setSessionRevision((revision) => revision + 1);
          setDialog(undefined);
        }}>Sign out</Button></div>
    </Modal>}
  </div>;
}
