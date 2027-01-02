// Small line drawings. Each sits beside words and is hidden from screen readers.
const PATHS = {
  home: "M3 11.5 12 4l9 7.5M5.5 10v9.5h13V10M10 19.5v-5h4v5",
  camera: "M4 8h3l1.5-2.5h7L17 8h3v11H4zM12 16.5a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4z",
  person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 20c.7-3.6 3.7-5.5 7.5-5.5 1 0 2 .1 2.8.4M15.5 18.5l2 2 3.5-4",
  mask: "M12 3 4.5 6v5.5c0 4.6 3 7.9 7.5 9.5 4.5-1.6 7.5-4.9 7.5-9.5V6zM9.5 9.5l5 5M14.5 9.5l-5 5",
  calendar: "M4.5 6h15v14h-15zM4.5 10.5h15M8.5 3.5v4M15.5 3.5v4",
  bill: "M6 3.5h12v17l-3-1.8-3 1.8-3-1.8-3 1.800zM9 8.5h6M9 12.5h6",
  mail: "M3.5 6h17v12h-17zM3.5 7l8.5 6.5L20.5 7",
  chat: "M4 5h16v11H10l-4.5 3.5V16H4z",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon(props: { name: IconName }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d={PATHS[props.name]} />
    </svg>
  );
}

/** The Kinsign mark: a seal with a tick, for "checked before it happens". */
export function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden="true" focusable="false">
      <path className="mark-back" d="M16 2 27 6v9c0 7.5-4.6 12.5-11 15C9.6 27.5 5 22.5 5 15V6z" />
      <path className="mark-tick" d="m10.5 16 4 4 7-8" />
    </svg>
  );
}
