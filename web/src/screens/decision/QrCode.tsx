// A QR code drawn in the browser as plain SVG shapes. Nothing is sent anywhere.
import qrcode from "qrcode-generator";
import { useMemo } from "react";

/** The empty border a scanner needs around the code, in modules. */
const QUIET = 4;

function draw(value: string): { size: number; path: string } {
  const qr = qrcode(0, "M");
  qr.addData(value);
  qr.make();
  const count = qr.getModuleCount();
  let path = "";
  for (let row = 0; row < count; row++) {
    for (let col = 0; col < count; col++) {
      if (qr.isDark(row, col)) path += `M${col + QUIET} ${row + QUIET}h1v1h-1z`;
    }
  }
  return { size: count + 2 * QUIET, path };
}

export function QrCode(props: { value: string; label: string }) {
  const { size, path } = useMemo(() => draw(props.value), [props.value]);
  return (
    <svg
      className="decision-qr"
      role="img"
      aria-label={props.label}
      viewBox={`0 0 ${size} ${size}`}
      shapeRendering="crispEdges"
    >
      <rect width={size} height={size} fill="#fff" />
      <path d={path} fill="#000" />
    </svg>
  );
}
