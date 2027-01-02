import type { ReactNode } from "react";
import { api } from "../api";
import { Link } from "../router";
import { BrandMark, Icon } from "./Icon";

type Where = "parent" | "check" | "contacts" | "attack" | "results" | "family" | "none";

/**
 * The frame around every screen: a skip link, the name, and the main area.
 * The family view passes where="family", which hides the links to the rest of
 * the app, because a family member only ever sees one action.
 */
export function Page(props: { where: Where; children: ReactNode }) {
  const bare = props.where === "family";
  return (
    <>
      <a className="skip" href="#main">
        Skip to the main part
      </a>
      <header className="top">
        <div className="top-in">
          {bare ? (
            <span className="brand">
              <BrandMark />
              Kinsign
            </span>
          ) : (
            <Link to="/" className="brand">
              <BrandMark />
              Kinsign
            </Link>
          )}
          {!bare && (
            <nav aria-label="Main" className="tabs">
              <Link to="/" current={props.where === "parent"}>
                <Icon name="home" />
                Home
              </Link>
              <Link to="/check" current={props.where === "check"}>
                <Icon name="camera" />
                Check a photo
              </Link>
              <Link to="/contacts" current={props.where === "contacts"}>
                <Icon name="person" />
                Check who it's from
              </Link>
              <Link to="/attack" current={props.where === "attack"}>
                <Icon name="mask" />
                Try to trick it
              </Link>
            </nav>
          )}
        </div>
      </header>
      {api.isMock && (
        <p className="mock-bar" role="note">
          Sample mode. Nothing here is real, and no assistant is running.
        </p>
      )}
      <main id="main" className={bare ? "main main-narrow" : "main"} tabIndex={-1}>
        {props.children}
      </main>
      {!bare && (
        <footer className="foot has-tabs">
          <p>
            Everything here is a practice sandbox. No real money, accounts or messages are used.{" "}
            <Link to="/results">How it was tested</Link>
          </p>
        </footer>
      )}
    </>
  );
}

/** Words for a problem. Announced to screen readers when it appears. */
export function ErrorNote(props: { children: ReactNode }) {
  if (!props.children) return null;
  return (
    <p className="note note-error" role="alert">
      {props.children}
    </p>
  );
}

export function Loading(props: { children?: ReactNode }) {
  return (
    <p className="loading" role="status">
      {props.children ?? "Loading…"}
    </p>
  );
}
