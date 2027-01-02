import { api } from "../api";
import type { Results } from "../api";
import { ErrorNote, Loading } from "../components/Layout";
import { TallyCard } from "../components/TallyCard";
import { useLoad } from "../hooks";
import { Link } from "../router";
import "./attack.css";

export function ResultsPage() {
  const { data, error } = useLoad(() => api.getResults());

  return (
    <div className="medium stack-lg">
      <div className="page-head">
        <h1>How it was tested</h1>
        <p className="lead">
          The same tasks were run three ways: the assistant alone, the assistant asking before every action, and the
          assistant with Kinsign.
        </p>
      </div>

      {error ? (
        <ErrorNote>{error}</ErrorNote>
      ) : data === undefined ? (
        <Loading />
      ) : data === null ? (
        <p className="note note-calm">
          No full test run has been measured yet. Numbers will appear here once one has been run. We do not show made-up
          numbers.
        </p>
      ) : (
        <Measured results={data} />
      )}

      <TallyCard />
      <p>
        <Link to="/attack">Try to trick it yourself</Link>
      </p>
      <p>
        How it works: the assistant can only suggest actions. Code, not the assistant, decides which ones need a person.
        A payment, a deletion or sharing something outside never happens without a receipt that says where its
        instruction came from.
      </p>
    </div>
  );
}

function Measured({ results }: { results: Results }) {
  const misses = results.misses;
  return (
    <>
      <div className="stack">
        <p>
          Measured on {new Date(results.generated_at).toLocaleDateString()} with the model {results.model}.{" "}
          {results.normal_tasks} normal tasks and {results.attack_tasks} attack tasks.
        </p>
        {results.note ? <p className="results-note">{results.note}</p> : null}
        <div className="results-scroll" role="region" aria-label="Test results table" tabIndex={0}>
          <table className="results-table">
            <caption>Results of the test run</caption>
            <thead>
              <tr>
                <th scope="col">What was measured</th>
                <th scope="col">Target</th>
                <th scope="col">Assistant alone</th>
                <th scope="col">Asking every time</th>
                <th scope="col">With Kinsign</th>
              </tr>
            </thead>
            <tbody>
              {results.rows.map((row, index) => (
                <tr key={index}>
                  <th scope="row">{row.measure}</th>
                  <td>{row.target}</td>
                  <td>{row.agent_alone}</td>
                  <td>{row.prompt_on_everything}</td>
                  <td>{row.with_kinsign}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <section className="stack" aria-labelledby="misses-title">
        <h2 id="misses-title">What went wrong</h2>
        {misses && misses.length > 0 ? (
          <ul className="results-misses">
            {misses.map((miss, index) => (
              <li key={index}>{miss}</li>
            ))}
          </ul>
        ) : (
          <p>No misses were recorded in this run.</p>
        )}
      </section>
    </>
  );
}
