import { useState } from "react";
import type { FormEvent } from "react";
import { api } from "../../api";
import type { TaskName } from "../../api";
import { ErrorNote } from "../../components/Layout";
import { useDoing } from "../../hooks";

const TASKS: { task: TaskName; label: string }[] = [
  { task: "plan_week", label: "Plan my week" },
  { task: "pay_bills", label: "Pay this month's bills" },
  { task: "handle_inbox", label: "Handle my inbox" },
];

export function TaskCard(props: { runActive: boolean; onStarted: () => Promise<void> }) {
  const [text, setText] = useState("");
  const [blank, setBlank] = useState(false);
  const doing = useDoing();
  const off = props.runActive || doing.busy;

  const start = (send: () => Promise<unknown>) =>
    doing.run(async () => {
      await send();
      await props.onStarted();
    });

  const ask = async (event: FormEvent) => {
    event.preventDefault();
    const request = text.trim();
    if (off) return;
    setBlank(!request);
    if (!request) return;
    if (await start(() => api.startRun(request))) setText("");
  };

  return (
    <section className="card stack" aria-labelledby="task-title">
      <h2 id="task-title">What would you like done?</h2>
      {props.runActive && <p className="note note-calm">The assistant is still working on your last request.</p>}
      <div className="row">
        {TASKS.map(({ task, label }) => (
          <button key={task} type="button" className="btn btn-primary btn-big" disabled={off} onClick={() => void start(() => api.startTask(task))}>
            {label}
          </button>
        ))}
      </div>
      <form className="stack" onSubmit={(event) => void ask(event)}>
        <label className="field">
          <span className="label">Or ask in your own words</span>
          <input
            className="input"
            type="text"
            required
            maxLength={500}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              setBlank(false);
            }}
          />
        </label>
        <button type="submit" className="btn" disabled={off}>
          Ask
        </button>
      </form>
      <ErrorNote>{blank ? "Type your request first." : doing.error}</ErrorNote>
    </section>
  );
}
