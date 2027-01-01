import { Container, getContainer } from "@cloudflare/containers";
import { env } from "cloudflare:workers";

// One instance for everyone: the server keeps each visitor's sandbox in memory,
// so all requests must reach the same process.
export class KinsignApp extends Container {
  defaultPort = 8080;
  sleepAfter = "30m";
  envVars = {
    GEMINI_API_KEY: env.GEMINI_API_KEY ?? "",
    KINSIGN_DATA_DIR: "/data",
    PORT: "8080",
  };
}

export default {
  async fetch(request, workerEnv) {
    return getContainer(workerEnv.KINSIGN_APP, "main").fetch(request);
  },
};
