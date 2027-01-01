import { Link, parseRoute, usePath } from "./router";
import { Page } from "./components/Layout";
import { AttackPage } from "./screens/AttackPage";
import { CheckPage } from "./screens/CheckPage";
import { ContactCheckPage } from "./screens/ContactCheckPage";
import { FamilyView } from "./screens/FamilyView";
import { ParentView } from "./screens/ParentView";
import { ResultsPage } from "./screens/ResultsPage";

export function App() {
  const route = parseRoute(usePath());
  switch (route.name) {
    case "parent":
      return (
        <Page where="parent">
          <ParentView />
        </Page>
      );
    case "family":
      return (
        <Page where="family">
          <FamilyView token={route.token} />
        </Page>
      );
    case "check":
      return (
        <Page where="check">
          <CheckPage />
        </Page>
      );
    case "attack":
      return (
        <Page where="attack">
          <AttackPage />
        </Page>
      );
    case "results":
      return (
        <Page where="results">
          <ResultsPage />
        </Page>
      );
    case "contacts":
      return (
        <Page where="contacts">
          <ContactCheckPage />
        </Page>
      );
    case "missing":
      return (
        <Page where="none">
          <div className="stack">
            <h1>That page does not exist</h1>
            <p>
              <Link to="/">Go to the home screen</Link>
            </p>
          </div>
        </Page>
      );
  }
}
