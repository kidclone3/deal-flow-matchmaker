import { beforeEach, describe, expect, it, vi } from "vitest";
import snapshot from "../../seed/partner_research_snapshot.json";
import { demoApi } from "./demoApi";

class MemoryStorage {
  private data = new Map<string, string>();
  getItem(key: string) { return this.data.get(key) ?? null; }
  setItem(key: string, value: string) { this.data.set(key, value); }
  removeItem(key: string) { this.data.delete(key); }
  clear() { this.data.clear(); }
}

Object.defineProperty(globalThis, "localStorage", { value: new MemoryStorage() });
Object.defineProperty(globalThis, "fetch", { value: vi.fn(async () => new Response(
  JSON.stringify(snapshot), { status: 200, headers: { "Content-Type": "application/json" } },
)) });

describe("hosted demo founder journey", () => {
  beforeEach(() => localStorage.clear());

  it("runs register, profile, research, top five and intro without a backend", async () => {
    const credentials = { email: "demo@startup.vn", password: "Founder123" };
    const user = await demoApi("/api/v1/auth/register", {
      method: "POST", body: JSON.stringify(credentials),
    });
    expect(user.role).toBe("founder");

    await demoApi("/api/v1/founder/profile", { method: "PATCH", body: JSON.stringify({
      company_name: "GreenLoop", website: "greenloop.vn", country: "Vietnam",
      sectors: ["ai"], stage: "seed", goals: ["funding"],
      problem: "Supply chains waste valuable materials.",
      solution: "AI software finds circular reuse opportunities.",
      target_customers: "Manufacturers", traction: "Two pilots", team_size: 5,
      collaboration_ask: "Seed investor introductions", goal_details: {}, visibility: {},
    }) });
    const researched = await demoApi("/api/v1/founder/research", { method: "POST" });
    expect(researched.profile.status).toBe("needs_review");
    await demoApi("/api/v1/founder/profile/confirm", { method: "POST" });
    const run = await demoApi("/api/v1/founder/matches/run", { method: "POST" });
    expect(run.count).toBe(5);

    const matches = await demoApi("/api/v1/founder/matches");
    expect(matches).toHaveLength(5);
    expect(matches.every((match: any) => match.partner_type === "investor")).toBe(true);
    expect(matches[0].partner_profile.snapshot.sources.length).toBeGreaterThan(0);

    await demoApi("/api/v1/founder/intro-requests", {
      method: "POST", body: JSON.stringify({ match_id: matches[0].id, founder_message: "Please review" }),
    });
    const intros = await demoApi("/api/v1/founder/intro-requests");
    expect(intros).toHaveLength(1);
    expect(intros[0].status).toBe("pending");
  });
});
