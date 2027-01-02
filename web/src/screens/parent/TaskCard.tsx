import { useState } from "react";
import type { FormEvent } from "react";
import { api } from "../../api";
import type { TaskName } from "../../api";
import { ErrorNote } from "../../components/Layout";
import { Icon } from "../../components/Icon";
import type { IconName } from "../../components/Icon";
import { useDoing } from "../../hooks";

const TASKS: { task: TaskName; label: string; icon: IconName }[] = [
  { task: "plan_week", label: "Plan my week", icon: "calendar" },
  { task: "pay_bills", label: "Pay this month's bills", icon: "bill" },
  { task: "handle_inbox", label: "Handle my inbox", icon: "mail" },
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
      <div className="tasks">
        {TASKS.map(({ task, label, icon }) => (
          <button key={task} type="button" className="btn btn-primary btn-big btn-task" disabled={off} onClick={() => void start(() => api.startTask(task))}>
            <Icon name={icon} />
            {label}
          </button>
        ))}
      </div>
      <form className="ask" onSubmit={(event) => void ask(event)}>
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
