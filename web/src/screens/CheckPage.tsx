import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, RefObject } from "react";
import { api, ApiError } from "../api";
import type { PhotoCheck, PhotoSign } from "../api";
import { ErrorNote, Loading } from "../components/Layout";
import { useDoing } from "../hooks";
import { canvasWork, preparePhoto } from "../photo";
import type { Picture } from "../photo";
import "./check.css";

const EXAMPLES = [
  { name: "A letter", path: "/samples/photo-letter.jpg" },
  { name: "A text message", path: "/samples/photo-text.jpg" },
  { name: "A listing", path: "/samples/photo-listing.jpg" },
];

const VERDICT_WORDS: Record<PhotoCheck["verdict"], string> = {
  likely_scam: "Likely a scam",
  be_careful: "Be careful",
  no_signs: "No common signs found",
  unreadable: "Could not read it",
};

const SOURCE_WORDS: Record<PhotoSign["source"], string> = {
  check: "Kinsign check",
  gemini: "Gemini’s reading",
};

const NO_CAMERA = "The camera could not be used. If you were asked and said no, that is why. You can still choose a photo.";

async function example(path: string): Promise<Blob> {
  const words = "That example could not be loaded. Please try again.";
  try {
    const response = await fetch(path, { credentials: "same-origin" });
    // A missing file can come back as the app's own page, so check it is a picture.
    const blob = response.ok ? await response.blob() : null;
    if (blob?.type.startsWith("image/")) return blob;
  } catch {
    throw new ApiError(0, words);
  }
  throw new ApiError(0, words);
}

export function CheckPage() {
  const [shown, setShown] = useState<{ result: PhotoCheck; preview: string } | null>(null);
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [asking, setAsking] = useState(false);
  const [cameraWords, setCameraWords] = useState("");
  const videoRef = useRef<HTMLVideoElement>(null);
  const resultRef = useRef<HTMLHeadingElement>(null);
  const cameraButton = useRef<HTMLButtonElement>(null);
  const captureButton = useRef<HTMLButtonElement>(null);
  /** Set when the camera button is about to come back and should take the focus. */
  const backToCamera = useRef(false);
  /** Goes up whenever a camera that has not arrived yet is no longer wanted. */
  const wanted = useRef(0);
  const { busy, error, run, clear } = useDoing();

  useEffect(
    () => () => {
      wanted.current += 1;
    },
    [],
  );

  // Turning the camera off covers leaving the page too.
  useEffect(() => {
    if (!stream) return;
    if (videoRef.current) videoRef.current.srcObject = stream;
    // The button that was pressed is gone, so move on to the next one.
    captureButton.current?.focus();
    return () => stream.getTracks().forEach((track) => track.stop());
  }, [stream]);

  useEffect(() => {
    if (shown) resultRef.current?.focus();
  }, [shown]);

  useEffect(() => {
    if (shown || stream || !backToCamera.current) return;
    backToCamera.current = false;
    cameraButton.current?.focus();
  }, [shown, stream]);

  const stopCamera = () => {
    wanted.current += 1;
    setAsking(false);
    setStream(null);
  };

  const startCamera = async () => {
    const mine = (wanted.current += 1);
    setCameraWords("");
    clear();
    setAsking(true);
    try {
      const found = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" } },
        audio: false,
      });
      if (mine !== wanted.current) return found.getTracks().forEach((track) => track.stop());
      setStream(found);
    } catch {
      if (mine === wanted.current) setCameraWords(NO_CAMERA);
    }
    if (mine === wanted.current) setAsking(false);
  };

  const check = (getPicture: () => Picture | Promise<Picture>) =>
    run(async () => {
      const prepared = await preparePhoto(await getPicture());
      const result = await api.checkPhoto(prepared.request);
      setShown({ result, preview: prepared.preview });
    });

  const capture = () => {
    const video = videoRef.current;
    if (!video) return;
    void check(() => {
      const picture = canvasWork.frame(video);
      stopCamera();
      return picture;
    });
  };

  const choose = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    // Let the same file be picked again after a problem.
    event.target.value = "";
    if (!file) return;
    stopCamera();
    void check(() => canvasWork.open(file));
  };

  const tryExample = (path: string) => {
    stopCamera();
    void check(async () => canvasWork.open(await example(path)));
  };

  const again = () => {
    backToCamera.current = true;
    clear();
    setCameraWords("");
    setShown(null);
  };

  return (
    <div className="stack-lg">
      <div className="page-head">
        <h1>Check a photo for a scam</h1>
        <p className="lead">
          Point it at a letter, a text or email on a screen, an offer, a listing or a QR code. You will see what looks
          wrong and what to do.
        </p>
        <p className="note check-privacy" role="note">
          Your photo is checked and then thrown away. It is not saved.
        </p>
      </div>

      {shown ? (
        <Result result={shown.result} preview={shown.preview} headingRef={resultRef} onAgain={again} />
      ) : (
        <div className="check-start">
          <div className="card stack check-take">
          {stream ? (
            <div className="stack">
              <video ref={videoRef} className="check-video" aria-label="What the camera sees" autoPlay playsInline muted />
              <button
                type="button"
                ref={captureButton}
                className="btn btn-primary btn-big btn-wide"
                disabled={busy}
                onClick={capture}
              >
                Check this
              </button>
              <button
                type="button"
                className="btn btn-wide"
                onClick={() => {
                  backToCamera.current = true;
                  stopCamera();
                }}
              >
                Stop the camera
              </button>
            </div>
          ) : (
            <button
              type="button"
              ref={cameraButton}
              className="btn btn-primary btn-big btn-wide"
              disabled={busy || asking}
              onClick={() => void startCamera()}
            >
              Use the camera
            </button>
          )}
          {cameraWords && (
            <p className="note" role="alert">
              {cameraWords}
            </p>
          )}

          <div className="field">
            <label className="label" htmlFor="check-file">
              Choose a photo
            </label>
            <input
              id="check-file"
              className="input check-file"
              type="file"
              accept="image/jpeg,image/png,image/webp"
             
              disabled={busy}
              onChange={choose}
            />
          </div>

          {busy && <Loading>Reading the photo…</Loading>}
          <ErrorNote>{error}</ErrorNote>
          </div>

          <div className="card stack" role="group" aria-labelledby="check-examples">
            <p id="check-examples" className="label">
              Or try an example
            </p>
            <div className="check-examples">
              {EXAMPLES.map((item) => (
                <button
                  type="button"
                  className="btn check-example"
                  key={item.path}
                  disabled={busy}
                  onClick={() => tryExample(item.path)}
                >
                  <img src={item.path} alt="" loading="lazy" />
                  {item.name}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function Result(props: {
  result: PhotoCheck;
  preview: string;
  headingRef: RefObject<HTMLHeadingElement | null>;
  onAgain: () => void;
}) {
  const { result } = props;
  const boxes = result.signs.flatMap((sign, index) => (sign.box ? [{ number: index + 1, box: sign.box }] : []));
  const percent = (fraction: number) => `${fraction * 100}%`;

  return (
    <div className="check-result">
      <div className={`verdict verdict-${result.verdict}`}>
        <p className="verdict-label">{VERDICT_WORDS[result.verdict]}</p>
        <h2 ref={props.headingRef} tabIndex={-1}>
          {result.headline}
        </h2>
      </div>

      {!result.gemini_read_it && (
        <p className="note" role="note">
          The words in the photo could not be read just now. Only the address in the QR code could be checked.
        </p>
      )}

      <div className="check-photo">
        <img
          src={props.preview}
          alt={boxes.length ? "Your photo. Numbered boxes mark the parts listed below." : "Your photo"}
        />
        {boxes.length > 0 && (
          <>
            <svg className="check-boxes" viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-hidden="true">
              {boxes.map(({ number, box }) => (
                <rect
                  key={number}
                  x={box.left * 1000}
                  y={box.top * 1000}
                  width={(box.right - box.left) * 1000}
                  height={(box.bottom - box.top) * 1000}
                />
              ))}
            </svg>
            {/* The numbers sit in a layer of their own so they are not stretched with the boxes. */}
            <svg className="check-numbers" aria-hidden="true">
              {boxes.map(({ number, box }) => (
                <svg key={number} x={percent(box.left)} y={percent(box.top)}>
                  <circle r="11" />
                  <text dy="0.35em">{number}</text>
                </svg>
              ))}
            </svg>
          </>
        )}
      </div>

      <div className="stack-lg check-findings">
      {result.signs.length > 0 && (
        <section className="stack" aria-labelledby="check-signs">
          <h3 id="check-signs">What we noticed</h3>
          <ol className="check-signs">
            {result.signs.map((sign, index) => (
              <li key={index}>
                <p>{sign.text}</p>
                {sign.quote && <blockquote className="check-quote plain">“{sign.quote}”</blockquote>}
                <span className="tag">{SOURCE_WORDS[sign.source]}</span>
              </li>
            ))}
          </ol>
        </section>
      )}

      {result.links.length > 0 && (
        <section className="stack" aria-labelledby="check-links">
          <h3 id="check-links">Links in the photo</h3>
          {/* Plain text only. A link from a stranger must never be one tap away. */}
          <ul className="check-links">
            {result.links.map((link, index) => (
              <li key={index}>
                <strong>{link.domain || link.address}</strong>
                {link.from_qr && " (from the QR code)"}
                {link.imitates && <span className="check-imitates">Looks like {link.imitates} but is not.</span>}
              </li>
            ))}
          </ul>
        </section>
      )}

      {result.advice.length > 0 && (
        <section className="card stack" aria-labelledby="check-advice">
          <h3 id="check-advice">What to do</h3>
          <ul>
            {result.advice.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </section>
      )}

      {result.text_read && (
        <details className="check-read">
          <summary>The words Gemini read</summary>
          <pre className="plain">{result.text_read}</pre>
        </details>
      )}

      <button type="button" className="btn btn-primary btn-big btn-wide" onClick={props.onAgain}>
        Check another photo
      </button>
      </div>
    </div>
  );
}
