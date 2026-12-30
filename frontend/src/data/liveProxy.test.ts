import { describe, expect, it } from "vitest";
import { isLoopbackRequest } from "./liveProxy";

const req = (h: Record<string, string>) => new Request("http://127.0.0.1:4321/api/live/MSFT/fit", { headers: h });

describe("isLoopbackRequest (SEC-8: private fit endpoint)", () => {
  it("allows same-origin browser requests and plain local tools", () => {
    expect(isLoopbackRequest(req({ host: "127.0.0.1:4321", "sec-fetch-site": "same-origin" }), "127.0.0.1")).toBe(true);
    expect(isLoopbackRequest(req({ host: "127.0.0.1:4321", origin: "http://127.0.0.1:4321" }), "127.0.0.1")).toBe(true);
    expect(isLoopbackRequest(req({ host: "localhost:4321" }), "::1")).toBe(true);
  });

  it("rejects another localhost port (another local dev server or tool)", () => {
    expect(isLoopbackRequest(req({ host: "127.0.0.1:4321", origin: "http://localhost:3000" }), "127.0.0.1")).toBe(false);
    expect(isLoopbackRequest(req({ host: "127.0.0.1:4321", "sec-fetch-site": "same-site" }), "127.0.0.1")).toBe(false);
  });

  it("rejects foreign hosts, opaque origins and LAN peers", () => {
    expect(isLoopbackRequest(req({ host: "evil.com" }))).toBe(false);
    expect(isLoopbackRequest(req({ host: "127.0.0.1:4321", origin: "null" }))).toBe(false);
    expect(isLoopbackRequest(req({ host: "127.0.0.1:4321", "sec-fetch-site": "cross-site" }))).toBe(false);
    expect(isLoopbackRequest(req({ host: "127.0.0.1:4321" }), "192.168.1.9")).toBe(false);
  });
});
