import { EDGES, MAX_CHARS, preparePhoto, QUALITIES, webLinks } from "./photo";
import type { Picture } from "./photo";

/** A stand-in picture whose size on the wire is decided by the test. */
function fake(chars: (edge: number, quality: number) => number, qr: () => Promise<string[]> = async () => []) {
  const tried: [number, number][] = [];
  const picture: Picture = {
    draw: (edge) => ({
      jpeg: (quality) => {
        tried.push([edge, quality]);
        return `data:image/jpeg;base64,${"A".repeat(chars(edge, quality))}`;
      },
      qrValues: qr,
    }),
  };
  return { picture, tried };
}

describe("webLinks", () => {
  it("keeps web addresses only, once each", () => {
    expect(
      webLinks(["WIFI:S:home;;", " http://a.example ", "tel:+12015550100", "HTTPS://B.example/x", "http://a.example", "javascript:alert(1)"]),
    ).toEqual(["http://a.example", "HTTPS://B.example/x"]);
  });

  it("keeps at most five", () => {
    expect(webLinks([1, 2, 3, 4, 5, 6, 7].map((n) => `https://${n}.example`))).toHaveLength(5);
  });
});

describe("preparePhoto", () => {
  it("sends the first drawing when it is small enough", async () => {
    const { picture, tried } = fake(() => 10, async () => ["https://a.example", "hello"]);
    const prepared = await preparePhoto(picture);
    expect(tried).toEqual([[1600, 0.85]]);
    expect(prepared.preview).toBe("data:image/jpeg;base64,AAAAAAAAAA");
    expect(prepared.request).toEqual({ image: "AAAAAAAAAA", mime_type: "image/jpeg", qr_links: ["https://a.example"] });
  });

  it("lowers the quality, then the size", async () => {
    const { picture, tried } = fake((edge) => (edge > 1280 ? MAX_CHARS : 10));
    await preparePhoto(picture);
    expect(tried).toEqual([...QUALITIES.map((q) => [1600, q]), [1280, 0.85]]);
  });

  it("gives up with plain words when nothing is small enough", async () => {
    const { picture, tried } = fake(() => MAX_CHARS);
    await expect(preparePhoto(picture)).rejects.toThrow("That photo is too large.");
    expect(tried).toHaveLength(EDGES.length * QUALITIES.length);
  });

  it("carries on when the QR code reader fails", async () => {
    const { picture } = fake(() => 10, async () => Promise.reject(new Error("no reader")));
    expect((await preparePhoto(picture)).request.qr_links).toEqual([]);
  });
});
