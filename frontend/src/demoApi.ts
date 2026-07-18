/* Browser-local API adapter for the public Vercel demo.

The production/local architecture remains FastAPI + Postgres. Vercel static demo mode
keeps one founder journey in localStorage so evaluators can use every screen without a
managed database or model key. Nothing in this module is presented as secure auth or a
shared NIC system.
*/

type DemoUser = { id: string; email: string; role: "founder" };
type DemoProfile = {
  entity_id: string | null;
  status: string;
  values: Record<string, any>;
  visibility: Record<string, string>;
  research?: any;
  updated_at?: string;
};
type DemoState = {
  users: Array<DemoUser & { password_hash: string }>;
  session_email?: string;
  profiles: Record<string, DemoProfile>;
  matches: Record<string, any[]>;
  intros: Record<string, any[]>;
};

const KEY = "dfm_vercel_demo_v1";
const EMPTY: DemoState = { users: [], profiles: {}, matches: {}, intros: {} };
let partnerCache: any[] | null = null;

function load(): DemoState {
  try { return { ...EMPTY, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; }
  catch { return structuredClone(EMPTY); }
}

function save(state: DemoState) { localStorage.setItem(KEY, JSON.stringify(state)); }
function emailOf(state: DemoState) {
  if (!state.session_email) throw new Error("cần đăng nhập");
  return state.session_email;
}
function profileOf(state: DemoState) {
  const email = emailOf(state);
  return state.profiles[email] || {
    entity_id: null, status: "not_started", values: {}, visibility: {}, research: null,
  };
}
async function digest(value: string) {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(bytes)).map((x) => x.toString(16).padStart(2, "0")).join("");
}
async function partners() {
  if (partnerCache) return partnerCache;
  const response = await fetch("/partner_research_snapshot.json");
  if (!response.ok) throw new Error("không tải được partner snapshot");
  partnerCache = (await response.json()).partners;
  return partnerCache!;
}
function normalize(value: string) {
  const aliases: Record<string, string> = {
    enterprise_ai: "ai", ai_agents: "ai", machine_learning: "ai", artificial_intelligence: "ai",
    clean_energy: "cleantech", renewable_energy: "cleantech", agriculture: "agritech",
    agtech: "agritech", healthcare: "healthtech", biotech: "healthtech", logistics: "supply_chain",
  };
  const key = value.toLowerCase().trim().replace(/[ -]+/g, "_");
  return aliases[key] || key;
}

async function makeMatches(profile: DemoProfile) {
  const goals: string[] = profile.values.goals || [];
  const sectors = new Set<string>((profile.values.sectors || []).map(normalize));
  const allowed = new Set<string>();
  if (goals.includes("funding")) allowed.add("investor");
  if (goals.includes("corporate_pilot")) allowed.add("corporation");
  if (goals.includes("rd_collaboration")) { allowed.add("university"); allowed.add("research_institution"); }
  const goalDetails = profile.values.goal_details || {};
  const ranked = (await partners()).filter((p) => allowed.has(p.type)).map((p, index) => {
    const partnerSectors = new Set<string>((p.sectors || []).map(normalize));
    const shared = [...sectors].filter((x) => partnerSectors.has(x));
    const sector = sectors.size ? 40 * shared.length / sectors.size : 10;
    let eligibility = 8;
    if (p.type === "investor" && profile.values.stage && p.stage) eligibility = 15;
    if (p.type === "corporation") {
      const pilot = goalDetails.corporate_pilot || {};
      eligibility += pilot.use_case ? 4 : 0;
      eligibility += pilot.kpi ? 3 : 0;
    }
    if (["university", "research_institution"].includes(p.type)) {
      const rd = goalDetails.rd_collaboration || {};
      eligibility += rd.domain ? 4 : 0;
      eligibility += rd.trl ? 3 : 0;
    }
    const geography = profile.values.country === p.country ? 10 : 7;
    const composite = Math.min(100, 30 + sector + eligibility + geography);
    const signal = shared.length ? shared.join(", ") : "chưa có sector giao nhau được xác nhận";
    return {
      id: index + 1, partner_name: p.name, partner_type: p.type,
      composite, confidence: [goals.length > 0, sectors.size > 0, !!profile.values.country,
        !!(profile.values.stage || Object.keys(goalDetails).length)].filter(Boolean).length / 4,
      rationale_vi: `${p.name} phù hợp với mục tiêu ${goals.join(", ")}. Tín hiệu lĩnh vực: ${signal}. Điểm được tạo bằng bộ quy tắc minh bạch ở chế độ hosted demo.`,
      rationale_en: `${p.name} fits the founder goal(s): ${goals.join(", ")}. Sector signal: ${signal}. This score uses the transparent hosted-demo ruleset.`,
      risk_vi: shared.length
        ? "Chưa có dữ liệu quan hệ ấm; NIC cần xác nhận mức độ quan tâm thực tế."
        : "Sector chưa giao nhau rõ; cần NIC kiểm tra use case trước khi giới thiệu.",
      risk_en: "NIC should validate current appetite and the relationship path before an introduction.",
      score_breakdown: { goal_type: 30, sector: Math.round(sector * 100) / 100,
        eligibility, geography, relationship: 0 },
      sector_overlap: sectors.size ? shared.length / sectors.size : null,
      semantic: null, mode: "hosted-demo",
      partner_profile: { snapshot: { checked_at: "2026-07-18", sources: p.sources || [] } },
    };
  });
  return ranked.sort((a, b) => b.composite - a.composite || a.partner_name.localeCompare(b.partner_name)).slice(0, 5)
    .map((item, index) => ({ ...item, id: index + 1 }));
}

export async function demoApi(path: string, options: RequestInit = {}): Promise<any> {
  const state = load();
  const method = options.method || "GET";
  const body = options.body ? JSON.parse(String(options.body)) : {};

  if (path === "/api/v1/auth/register" && method === "POST") {
    const email = String(body.email || "").trim().toLowerCase();
    if (!/^\S+@\S+\.\S+$/.test(email)) throw new Error("email không hợp lệ");
    if (String(body.password || "").length < 8 || !/[A-Za-z]/.test(body.password) || !/\d/.test(body.password))
      throw new Error("mật khẩu cần tối thiểu 8 ký tự, có chữ và số");
    if (state.users.some((u) => u.email === email)) throw new Error("email đã được đăng ký trên trình duyệt này");
    const user: DemoUser = { id: crypto.randomUUID(), email, role: "founder" };
    state.users.push({ ...user, password_hash: await digest(body.password) });
    state.session_email = email; save(state); return user;
  }
  if (path === "/api/v1/auth/login" && method === "POST") {
    const email = String(body.email || "").trim().toLowerCase();
    const user = state.users.find((u) => u.email === email);
    if (!user || user.password_hash !== await digest(String(body.password || "")))
      throw new Error("email hoặc mật khẩu không đúng");
    state.session_email = email; save(state);
    return { id: user.id, email: user.email, role: user.role };
  }
  if (path === "/api/v1/auth/me") {
    const email = emailOf(state); const user = state.users.find((u) => u.email === email)!;
    return { id: user.id, email: user.email, role: user.role };
  }
  if (path === "/api/v1/auth/logout" && method === "POST") {
    delete state.session_email; save(state); return undefined;
  }
  if (path === "/api/v1/founder/profile" && method === "GET") return profileOf(state);
  if (path === "/api/v1/founder/profile" && method === "PATCH") {
    const email = emailOf(state); const previous = profileOf(state);
    const profile: DemoProfile = { entity_id: previous.entity_id || `startup:hosted-${Date.now()}`,
      status: "draft", values: body, visibility: body.visibility || {}, research: previous.research,
      updated_at: new Date().toISOString() };
    state.profiles[email] = profile; state.matches[email] = []; save(state); return profile;
  }
  if (path === "/api/v1/founder/research" && method === "POST") {
    const email = emailOf(state); const profile = profileOf(state);
    if (!profile.entity_id) throw new Error("hãy lưu hồ sơ trước khi research");
    let url = String(profile.values.website || ""); if (!url.startsWith("http")) url = "https://" + url;
    profile.status = "needs_review";
    profile.research = { mode: "hosted-demo", checked_at: new Date().toISOString().slice(0, 10),
      summary: `Website công khai của ${profile.values.company_name}. Hosted demo ghi nhận URL để founder review; không tuyên bố nội dung chưa xác minh.`,
      suggestions: {}, sources: [{ url, tier: "founder_provided", observed_at: new Date().toISOString().slice(0, 10), confidence: .7 }] };
    state.profiles[email] = profile; save(state);
    return { id: crypto.randomUUID(), mode: "hosted-demo", status: "completed", profile };
  }
  if (path === "/api/v1/founder/profile/confirm" && method === "POST") {
    const email = emailOf(state); const profile = profileOf(state); profile.status = "ready";
    state.profiles[email] = profile; save(state); return profile;
  }
  if (path === "/api/v1/founder/matches/run" && method === "POST") {
    const email = emailOf(state); const profile = profileOf(state);
    if (profile.status !== "ready") throw new Error("hãy review và xác nhận hồ sơ trước khi matching");
    state.matches[email] = await makeMatches(profile); save(state);
    return { trace_id: `hosted:${Date.now()}`, mode: "hosted-demo", count: state.matches[email].length };
  }
  if (path === "/api/v1/founder/matches" && method === "GET") return state.matches[emailOf(state)] || [];
  const matchDetail = path.match(/^\/api\/v1\/founder\/matches\/(\d+)$/);
  if (matchDetail && method === "GET") {
    const match = (state.matches[emailOf(state)] || []).find((x) => x.id === Number(matchDetail[1]));
    if (!match) throw new Error("không tìm thấy match"); return match;
  }
  if (path === "/api/v1/founder/intro-requests" && method === "POST") {
    const email = emailOf(state); const match = (state.matches[email] || []).find((x) => x.id === Number(body.match_id));
    if (!match) throw new Error("match không thuộc hồ sơ của bạn");
    const current = state.intros[email] || [];
    if (current.some((x) => x.match_id === match.id)) throw new Error("đã có yêu cầu giới thiệu cho match này");
    const item = { id: crypto.randomUUID(), match_id: match.id, partner_name: match.partner_name,
      composite: match.composite, founder_message: body.founder_message, status: "pending",
      created_at: new Date().toISOString() };
    state.intros[email] = [item, ...current]; save(state); return item;
  }
  if (path === "/api/v1/founder/intro-requests" && method === "GET") return state.intros[emailOf(state)] || [];
  throw new Error(`Hosted demo chưa hỗ trợ endpoint ${path}`);
}
