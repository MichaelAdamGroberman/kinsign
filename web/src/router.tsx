// A very small router: five addresses, no library.
import { useSyncExternalStore } from "react";
import type { MouseEvent, ReactNode } from "react";

export type Route =
  | { name: "parent" }
  | { name: "family"; token: string }
  | { name: "check" }
  | { name: "attack" }
  | { name: "results" }
  | { name: "contacts" }
  | { name: "missing" };

export function parseRoute(pathname: string): Route {
  const path = pathname.replace(/\/+$/, "") || "/";
  if (path === "/") return { name: "parent" };
  if (path === "/check") return { name: "check" };
  if (path === "/attack") return { name: "attack" };
  if (path === "/results") return { name: "results" };
  if (path === "/contacts") return { name: "contacts" };
  const family = /^\/family\/([^/]+)$/.exec(path);
  if (family?.[1]) return { name: "family", token: decodeURIComponent(family[1]) };
  return { name: "missing" };
}

const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  window.addEventListener("popstate", listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("popstate", listener);
  };
}

export function navigate(path: string): void {
  if (path !== window.location.pathname) window.history.pushState(null, "", path);
  listeners.forEach((listener) => listener());
  window.scrollTo(0, 0);
}

export function usePath(): string {
  return useSyncExternalStore(subscribe, () => window.location.pathname);
}

/** A link inside the app. It stays a real link, so the keyboard and "open in new tab" work. */
export function Link(props: { to: string; className?: string; current?: boolean; children: ReactNode }) {
  const onClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(props.to);
  };
  return (
    <a href={props.to} className={props.className} aria-current={props.current ? "page" : undefined} onClick={onClick}>
      {props.children}
    </a>
  );
}
