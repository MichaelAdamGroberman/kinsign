// Gets a photo ready to send: smaller, as a JPEG, with the web addresses from any QR code.
// The canvas work sits behind `canvasWork`, because the test browser has no canvas.
import { ApiError } from "./api/types";
import type { PhotoCheckRequest } from "./api/types";

export const EDGES = [1600, 1280, 1024, 800];
export const QUALITIES = [0.85, 0.7, 0.55];
/** The server takes a little more than this. */
export const MAX_CHARS = 2_600_000;

export interface Drawing {
  /** A data: URL, because the page's security policy refuses blob: images. */
  jpeg(quality: number): string;
  /** Whatever the QR codes in the drawing say. */
  qrValues(): Promise<string[]>;
}

export interface Picture {
  /** Draw it with the long edge no longer than this. It is never made bigger. */
  draw(maxEdge: number): Drawing;
}

export interface Prepared {
  request: PhotoCheckRequest;
  preview: string;
}

/** Only web addresses are sent on. A QR code can also hold Wi-Fi passwords, phone numbers and more. */
export function webLinks(values: string[]): string[] {
  const links = values.map((value) => value.trim()).filter((value) => /^https?:\/\//i.test(value));
  return [...new Set(links)].slice(0, 5);
}

const base64Of = (url: string) => url.slice(url.indexOf(",") + 1);

/** Lower the quality, then the size, until the photo is small enough to send. */
export async function preparePhoto(picture: Picture): Promise<Prepared> {
  let qrLinks: string[] | null = null;
  for (const edge of EDGES) {
    const drawing = picture.draw(edge);
    // Read QR codes from the largest drawing, where they are sharpest.
    qrLinks ??= webLinks(await drawing.qrValues().catch(() => []));
    for (const quality of QUALITIES) {
      const preview = drawing.jpeg(quality);
      const image = base64Of(preview);
      if (image.length < MAX_CHARS) {
        return { preview, request: { image, mime_type: "image/jpeg", qr_links: qrLinks } };
      }
    }
  }
  throw new ApiError(0, "That photo is too large.");
}

interface Detector {
  detect(source: HTMLCanvasElement): Promise<{ rawValue: string }[]>;
}
type DetectorClass = new (options: { formats: string[] }) => Detector;

async function readQr(canvas: HTMLCanvasElement, context: CanvasRenderingContext2D): Promise<string[]> {
  const Native = (window as Window & { BarcodeDetector?: DetectorClass }).BarcodeDetector;
  if (Native) {
    try {
      const found = await new Native({ formats: ["qr_code"] }).detect(canvas);
      return found.map((code) => code.rawValue);
    } catch {
      // Some browsers have the class but cannot use it here. Fall through.
    }
  }
  const { default: jsQR } = await import("jsqr");
  const { data, width, height } = context.getImageData(0, 0, canvas.width, canvas.height);
  const code = jsQR(data, width, height);
  return code ? [code.data] : [];
}

function picture(source: CanvasImageSource, width: number, height: number): Picture {
  return {
    draw(maxEdge) {
      const scale = Math.min(1, maxEdge / Math.max(width, height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      const context = canvas.getContext("2d");
      if (!context) throw new ApiError(0, "This browser could not prepare the photo.");
      // JPEG has no see-through parts, so put white behind them.
      context.fillStyle = "#fff";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(source, 0, 0, canvas.width, canvas.height);
      return {
        jpeg: (quality) => canvas.toDataURL("image/jpeg", quality),
        qrValues: () => readQr(canvas, context),
      };
    },
  };
}

export const canvasWork = {
  async open(file: Blob): Promise<Picture> {
    let bitmap: ImageBitmap;
    try {
      bitmap = await createImageBitmap(file);
    } catch {
      throw new ApiError(0, "That file could not be opened as a picture. Choose a JPEG, PNG or WEBP photo.");
    }
    return picture(bitmap, bitmap.width, bitmap.height);
  },

  /** The camera's current frame, copied at once so the camera can be turned off. */
  frame(video: HTMLVideoElement): Picture {
    const { videoWidth, videoHeight } = video;
    if (!videoWidth || !videoHeight) {
      throw new ApiError(0, "The camera is not ready yet. Wait a moment and try again.");
    }
    const still = document.createElement("canvas");
    still.width = videoWidth;
    still.height = videoHeight;
    still.getContext("2d")?.drawImage(video, 0, 0);
    return picture(still, videoWidth, videoHeight);
  },
};
