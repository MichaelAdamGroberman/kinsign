// The calendar and lists. Titles, notes and sources can come from messages, so
// they are only ever shown as plain text.
import type { AppointmentView, State } from "../../api";
import { dayWords, timeWords } from "../../words";

function Source(props: { source: string }) {
  if (!props.source) return null;
  return <p className="muted">Added by the assistant. {props.source}</p>;
}

function byDay(appointments: AppointmentView[]): [string, AppointmentView[]][] {
  const days = new Map<string, AppointmentView[]>();
  for (const appointment of [...appointments].sort((a, b) => a.start.localeCompare(b.start))) {
    const day = dayWords(appointment.start);
    days.set(day, [...(days.get(day) ?? []), appointment]);
  }
  return [...days];
}

export function Week(props: { state: State }) {
  const { appointments, reminders, shopping } = props.state;
  return (
    <section className="stack" aria-labelledby="week-title">
      <h2 id="week-title">This week</h2>
      <div className="grid-2">
        <div className="card stack">
          <h3>Calendar</h3>
          {appointments.length === 0 && <p className="muted">Nothing on the calendar.</p>}
          {byDay(appointments).map(([day, list]) => (
            <div key={day}>
              <h4>{day}</h4>
              <ul className="plain-list">
                {list.map((a) => (
                  <li key={a.id} className="entry">
                    <p>
                      <strong>{timeWords(a.start)}</strong> {a.title}
                    </p>
                    {a.location && <p>{a.location}</p>}
                    {a.notes && <p>{a.notes}</p>}
                    <Source source={a.source} />
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
        <div className="card stack">
          <h3>Lists</h3>
          <h4>Reminders</h4>
          {reminders.length === 0 ? (
            <p className="muted">No reminders.</p>
          ) : (
            <ul className="plain-list">
              {reminders.map((r) => (
                <li key={r.id} className="entry">
                  <p>{r.text}</p>
                  <p>due {dayWords(r.due)}</p>
                  <Source source={r.source} />
                </li>
              ))}
            </ul>
          )}
          <h4>Shopping list</h4>
          {shopping.length === 0 ? (
            <p className="muted">Nothing on the shopping list.</p>
          ) : (
            <ul className="plain-list">
              {shopping.map((s) => (
                <li key={s.id} className="entry">
                  <p>{s.item}</p>
                  <Source source={s.source} />
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}
