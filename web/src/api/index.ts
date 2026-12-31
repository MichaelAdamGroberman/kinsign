import { httpApi } from "./http";
import { createMockApi } from "./mock";
import type { Api } from "./types";

export * from "./types";

// The mock switch. `npm run dev:mock` and `npm run build:mock` set VITE_MOCK,
// and tests always use the mock. Everything else talks to the server.
const useMock = import.meta.env.VITE_MOCK === "1" || import.meta.env.MODE === "test";

export const api: Api = useMock ? createMockApi() : httpApi;
