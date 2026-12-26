import React, { useEffect, useRef, useState } from "react";
import {
  AuthUser, CartSnapshot, DietType, DishItem, OrderEventItem, OrderPreview,
  RestaurantCard, TraceEvent, addCartItem, cancelOrder, clearCart, fetchCart,
  fetchMe, fetchMemory, fetchMenu, fetchRestaurants, loginUser, mintDemoToken,
  placeOrder, previewOrder, setCartItemQuantity, signupUser, streamChat,
  subscribeOrderEvents, updateMe,
} from "./api";

type ChatMsg = { id: string; role: "user" | "assistant"; content: string; trace: TraceEvent[] };
type DietOption = DietType | "vegan";
type NavTab = "home" | "chat" | "restaurants" | "tracking";
type AuthMode = "login" | "signup";
type FieldErrors = {
  firstName?: string; lastName?: string; email?: string;
  password?: string; confirmPassword?: string; form?: string;
};

const ALLERGEN_OPTIONS = ["peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish"];
const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const CITY_COORDS: Record<string, [number, number]> = {
  Bengaluru: [12.97146, 77.5877], Chennai: [13.08131, 80.28217], Delhi: [28.61817, 77.20768],
  Hyderabad: [17.39148, 78.48703], Mumbai: [19.07072, 72.8796], Pune: [18.52122, 73.86615],
};
const ORDER_STEPS = [
  { key: "PLACED", label: "Ordered" },
  { key: "ACCEPTED", label: "Accepted" },
  { key: "PREPARING", label: "Preparing" },
  { key: "OUT_FOR_DELIVERY", label: "Out for delivery" },
  { key: "DELIVERED", label: "Delivered" },
];
const QUICK_PROMPTS = ["spicy under 300 in 30 minutes", "show my cart", "order my usual", "something nice"];
const EMPTY_CART: CartSnapshot = {
  restaurant_id: null, restaurant_name: null, items: [],
  total_amount: 0, eta_minutes: 0, item_count: 0, cart_hash: null,
};
const TOKEN_KEY = "twiggy_token";
const MODE_KEY = "twiggy_session_mode";
const NAME_RE = /^[\p{L}][\p{L}\s'-]*$/u;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

function nearestCity(lat: number, lng: number): string {
  let best = "Bengaluru"; let bestDist = Infinity;
  for (const [city, [clat, clng]] of Object.entries(CITY_COORDS)) {
    const d = (lat - clat) ** 2 + (lng - clng) ** 2;
    if (d < bestDist) { bestDist = d; best = city; }
  }
  return best;
}

function cuisineEmoji(cuisine: string): string {
  const c = cuisine.toLowerCase();
  if (c.includes("biryani")) return "🍛";
  if (c.includes("south")) return "🥘";
  if (c.includes("north")) return "🍲";
  if (c.includes("chinese")) return "🍜";
  if (c.includes("street")) return "🌮";
  if (c.includes("dessert")) return "🍰";
  if (c.includes("sea")) return "🦐";
  if (c.includes("healthy")) return "🥗";
  return "🍽️";
}

function cleanSpaces(value: string): string { return value.trim().replace(/\s+/g, " "); }

function formatTime(ts?: string): string {
  if (!ts) return "";
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function validateName(raw: string, label: string, required: boolean): string | undefined {
  const value = cleanSpaces(raw);
  if (!value) return required ? `${label} is required.` : undefined;
  const minLen = required ? 2 : 1;
  if (value.length < minLen || value.length > 40) return `${label} must be ${minLen}–40 characters.`;
  if (!NAME_RE.test(value)) return `${label} can only contain letters, spaces, hyphens (-), or apostrophes (').`;
  return undefined;
}

function renderInlineBold(text: string): React.ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, idx) =>
    part.startsWith("**") && part.endsWith("**")
      ? <strong key={idx}>{part.slice(2, -2)}</strong>
      : <React.Fragment key={idx}>{part}</React.Fragment>
  );
}

function renderChatText(content: string): React.ReactNode {
  if (!content) return null;
  return (
    <div>
      {content.split("\n").map((line, i) =>
        line.startsWith("### ")
          ? <div key={i} style={{ fontWeight: 700, marginTop: 4 }}>{renderInlineBold(line.slice(4))}</div>
          : <div key={i} style={{ whiteSpace: "pre-wrap" }}>{renderInlineBold(line)}</div>
      )}
    </div>
  );
}

export default function App() {
  const [token, setToken] = useState("");
  const [sessionMode, setSessionMode] = useState<"user" | "demo" | null>(null);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [booting, setBooting] = useState(true);

  const [tab, setTab] = useState<NavTab>("home");
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [profileMenuOpen, setProfileMenuOpen] = useState(false);
  const [logoutModalOpen, setLogoutModalOpen] = useState(false);

  const [dietOption, setDietOption] = useState<DietOption>("veg");
  const [profile, setProfile] = useState<{ diet: DietType; allergens: string[]; city: string; budget: number }>({
    diet: "veg", allergens: ["peanut"], city: "Bengaluru", budget: 500,
  });
  const [address, setAddress] = useState("Central Bengaluru");
  const [locating, setLocating] = useState(false);

  const [authMode, setAuthMode] = useState<AuthMode>("login");
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [authLoading, setAuthLoading] = useState(false);
  const [demoLoading, setDemoLoading] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});

  const [toast, setToast] = useState("");
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);

  const [restaurants, setRestaurants] = useState<RestaurantCard[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedRest, setSelectedRest] = useState<RestaurantCard | null>(null);
  const [menuDishes, setMenuDishes] = useState<DishItem[]>([]);

  const [cart, setCart] = useState<CartSnapshot>(EMPTY_CART);
  const [preview, setPreview] = useState<OrderPreview | null>(null);
  const [highValAck, setHighValAck] = useState(false);

  const [activeOrderId, setActiveOrderId] = useState<string | null>(null);
  const [orderEvents, setOrderEvents] = useState<OrderEventItem[]>([]);
  const [memoryHint, setMemoryHint] = useState<string | null>(null);
  const [completedCount, setCompletedCount] = useState(0);

  const lastEventIdRef = useRef(0);
  const chatEndRef = useRef<HTMLDivElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  const pwHasLen = password.length >= 8 && password.length <= 128;
  const pwHasLetter = /[A-Za-z]/.test(password);
  const pwHasNumber = /\d/.test(password);

  function showError(err: unknown) {
    setToast(err instanceof Error ? err.message : String(err));
    setTimeout(() => setToast(""), 5000);
  }

  function resetWorkspaceState() {
    setCart(EMPTY_CART); setPreview(null); setHighValAck(false);
    setActiveOrderId(null); setOrderEvents([]); setSelectedRest(null);
    setMenuDishes([]); setSearchQuery(""); lastEventIdRef.current = 0;
  }

  async function hydrateWorkspace(
    activeToken: string,
    activeProfile: { diet: DietType; allergens: string[]; city: string; budget: number },
    greetingName?: string
  ) {
    resetWorkspaceState();
    setMessages([{
      id: "welcome", role: "assistant", trace: [],
      content: `${greetingName ? `Welcome, **${greetingName}**! ` : ""}Ready for **${activeProfile.city}** (${activeProfile.diet}${activeProfile.allergens.length ? `, no ${activeProfile.allergens.join(", ")}` : ""}). Ask me for dishes or browse restaurants on Home.`,
    }]);
    const [c, rs, mem] = await Promise.all([
      fetchCart(activeToken),
      fetchRestaurants(activeToken, { city: activeProfile.city }),
      fetchMemory(activeToken),
    ]);
    setCart(c); setRestaurants(rs);
    setMemoryHint(mem.suggestion_prompt);
    setCompletedCount(mem.order_count || 0);
  }

  function syncUserProfileToState(u: AuthUser) {
    const nextProfile = {
      diet: u.diet, allergens: u.allergens || [],
      city: u.city || "Bengaluru", budget: u.default_budget || 500,
    };
    setProfile(nextProfile);
    setDietOption(u.diet);
    setAddress(u.address || `Central ${u.city || "Bengaluru"}`);
    return nextProfile;
  }

  useEffect(() => {
    let active = true;
    async function restore() {
      const savedToken = localStorage.getItem(TOKEN_KEY);
      const savedMode = localStorage.getItem(MODE_KEY) as "user" | "demo" | null;
      if (!savedToken || !savedMode) { if (active) setBooting(false); return; }
      try {
        const me = await fetchMe(savedToken);
        if (!active) return;
        const nextProfile = syncUserProfileToState(me);
        setToken(savedToken); setUser(me); setSessionMode(savedMode);
        await hydrateWorkspace(savedToken, nextProfile, savedMode === "user" ? me.name : undefined);
      } catch {
        localStorage.removeItem(TOKEN_KEY);
        localStorage.removeItem(MODE_KEY);
      } finally {
        if (active) setBooting(false);
      }
    }
    void restore();
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => { chatEndRef.current?.scrollIntoView({ behavior: "smooth" }); }, [messages]);

  useEffect(() => {
    function onDocClick(e: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setProfileMenuOpen(false);
      }
    }
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  useEffect(() => {
    if (!token || !activeOrderId) return;
    const ac = new AbortController();
    subscribeOrderEvents(
      token, activeOrderId, lastEventIdRef.current,
      (id, ev) => {
        if (id > lastEventIdRef.current) lastEventIdRef.current = id;
        setOrderEvents((prev) => (prev.some((p) => p.id === id) ? prev : [...prev, ev]));
        if (ev.status === "DELIVERED") setCompletedCount((n) => n + 1);
      },
      ac.signal
    ).catch(() => {});
    return () => ac.abort();
  }, [token, activeOrderId]);

  function performLogout() {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(MODE_KEY);
    setToken(""); setUser(null); setSessionMode(null); setMessages([]);
    setProfileMenuOpen(false); setLogoutModalOpen(false);
    resetWorkspaceState(); setErrors({}); setPassword(""); setConfirmPassword(""); setTab("home");
  }

  function requestLogout() {
    setProfileMenuOpen(false);
    setLogoutModalOpen(true);
  }

  async function handleStartDemo(overrideProfile = profile) {
    setDemoLoading(true); setErrors({}); setProfileMenuOpen(false);
    try {
      const data = await mintDemoToken(overrideProfile);
      localStorage.setItem(TOKEN_KEY, data.token);
      localStorage.setItem(MODE_KEY, "demo");
      setToken(data.token); setSessionMode("demo"); setUser(null);
      await hydrateWorkspace(data.token, overrideProfile);
    } catch (e) {
      setErrors({ form: e instanceof Error ? e.message : "Could not start demo session." });
      showError(e);
    } finally { setDemoLoading(false); }
  }

  async function handleAuthSubmit(e: React.FormEvent) {
    e.preventDefault();
    const nextErrors: FieldErrors = {};
    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail || !EMAIL_RE.test(cleanEmail)) nextErrors.email = "Enter a valid email address.";
    if (authMode === "signup") {
      const fnErr = validateName(firstName, "First name", true);
      const lnErr = validateName(lastName, "Last name", false);
      if (fnErr) nextErrors.firstName = fnErr;
      if (lnErr) nextErrors.lastName = lnErr;
      if (!pwHasLen || !pwHasLetter || !pwHasNumber) nextErrors.password = "Use 8–128 characters with at least 1 letter and 1 number.";
      if (confirmPassword !== password) nextErrors.confirmPassword = "Passwords do not match.";
    } else if (!password) nextErrors.password = "Enter your password.";
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length > 0) return;

    setAuthLoading(true);
    try {
      const res = authMode === "signup"
        ? await signupUser({
            name: [cleanSpaces(firstName), cleanSpaces(lastName)].filter(Boolean).join(" "),
            email: cleanEmail, password, city: profile.city, diet: profile.diet,
            allergens: profile.allergens, address: `Central ${profile.city}`, default_budget: profile.budget,
          })
        : await loginUser({ email: cleanEmail, password });
      localStorage.setItem(TOKEN_KEY, res.token);
      localStorage.setItem(MODE_KEY, "user");
      const nextProfile = syncUserProfileToState(res.user);
      setToken(res.token); setUser(res.user); setSessionMode("user");
      await hydrateWorkspace(res.token, nextProfile, res.user.name);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Authentication failed.";
      if (authMode === "login") setErrors({ form: "Invalid email or password." });
      else if (msg.toLowerCase().includes("already") || msg.includes("409")) setErrors({ email: "An account with this email already exists." });
      else setErrors({ form: msg });
    } finally { setAuthLoading(false); }
  }

  async function applyProfile(nextProfile: { diet: DietType; allergens: string[]; city: string; budget: number }) {
    setProfile(nextProfile);
    if (!token) return;
    try {
      if (sessionMode === "user") {
        const updatedUser = await updateMe(token, {
          diet: nextProfile.diet, allergens: nextProfile.allergens,
          city: nextProfile.city, address, default_budget: nextProfile.budget,
        });
        setUser(updatedUser);
        setRestaurants(await fetchRestaurants(token, { query: searchQuery, city: nextProfile.city }));
        if (selectedRest) {
          const menuData = await fetchMenu(token, selectedRest.id);
          setSelectedRest(menuData.restaurant); setMenuDishes(menuData.dishes);
        }
      } else {
        const data = await mintDemoToken(nextProfile);
        localStorage.setItem(TOKEN_KEY, data.token);
        setToken(data.token);
        await hydrateWorkspace(data.token, nextProfile);
      }
    } catch (err) { showError(err); }
  }

  function handleDietChange(val: DietOption) {
    setDietOption(val);
    if (val === "vegan") {
      void applyProfile({ ...profile, diet: "veg", allergens: Array.from(new Set([...profile.allergens, "dairy", "egg"])) });
    } else {
      void applyProfile({ ...profile, diet: val });
    }
  }

  function toggleAllergen(name: string) {
    const next = profile.allergens.includes(name)
      ? profile.allergens.filter((a) => a !== name)
      : [...profile.allergens, name];
    void applyProfile({ ...profile, allergens: next });
  }

  function handleUseGps() {
    if (!navigator.geolocation) { showError("Geolocation is not supported in this browser."); return; }
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const city = nearestCity(pos.coords.latitude, pos.coords.longitude);
        setAddress(`GPS (${pos.coords.latitude.toFixed(4)}, ${pos.coords.longitude.toFixed(4)}) · ${city}`);
        setLocating(false);
        void applyProfile({ ...profile, city });
      },
      () => { setLocating(false); showError("Location permission denied. Pick a city manually."); },
      { timeout: 8000 }
    );
  }

  async function sendMessage(text: string) {
    if (!token || !text.trim() || sending) return;
    const userText = text.trim();
    setInput(""); setSending(true); setTab("chat");
    const asstId = `a-${Date.now()}`;
    setMessages((prev) => [
      ...prev,
      { id: `u-${Date.now()}`, role: "user", content: userText, trace: [] },
      { id: asstId, role: "assistant", content: "", trace: [] },
    ]);
    try {
      await streamChat(token, userText, (event, data) => {
        if (event === "text_delta") {
          setMessages((prev) => prev.map((m) => m.id === asstId ? { ...m, content: m.content + String(data.text || "") } : m));
        } else if (event === "tool_start" || event === "tool_result" || event === "guardrail_blocked") {
          setMessages((prev) => prev.map((m) => m.id === asstId ? { ...m, trace: [...m.trace, { event, ...(data as object) } as TraceEvent] } : m));
        } else if (event === "cart_updated") {
          setCart(data as unknown as CartSnapshot); setPreview(null);
        } else if (event === "order_placed" && data.order_id) {
          setActiveOrderId(String(data.order_id)); setOrderEvents([]); lastEventIdRef.current = 0;
        }
      });
    } catch (e) { showError(e); } finally { setSending(false); }
  }

  async function handleSearchRestaurants(e?: React.FormEvent) {
    e?.preventDefault();
    if (!token) return;
    try {
      setRestaurants(await fetchRestaurants(token, { query: searchQuery, city: profile.city }));
      setSelectedRest(null);
      if (tab === "chat" || tab === "tracking") setTab("restaurants");
    } catch (err) { showError(err); }
  }

  async function openRestaurant(rest: RestaurantCard) {
    if (!token) return;
    try {
      const data = await fetchMenu(token, rest.id);
      setSelectedRest(data.restaurant); setMenuDishes(data.dishes); setTab("restaurants");
    } catch (err) { showError(err); }
  }

  async function handleAddDish(dish: DishItem) {
    if (!token) return;
    try { setCart(await addCartItem(token, dish.id, 1, false)); setPreview(null); setToast(""); }
    catch (err) { showError(err); }
  }

  async function handleQtyChange(dishId: string, nextQty: number) {
    if (!token) return;
    try { setCart(await setCartItemQuantity(token, dishId, nextQty)); setPreview(null); }
    catch (err) { showError(err); }
  }

  async function handleClearCart() {
    if (!token) return;
    try { setCart(await clearCart(token)); setPreview(null); }
    catch (err) { showError(err); }
  }

  async function handlePreviewOrder() {
    if (!token) return;
    try { setPreview(await previewOrder(token)); setHighValAck(false); }
    catch (err) { showError(err); }
  }

  async function handlePlaceOrder() {
    if (!token || !preview) return;
    try {
      const res = await placeOrder(token, preview.confirmation_id, highValAck);
      setActiveOrderId(res.order_id);
      setOrderEvents(res.events || []);
      lastEventIdRef.current = res.events?.length ? res.events[res.events.length - 1].id : 0;
      setCart(EMPTY_CART); setPreview(null); setHighValAck(false); setTab("tracking");
    } catch (err) { showError(err); }
  }

  async function handleCancelOrder() {
    if (!token || !activeOrderId) return;
    try { await cancelOrder(token, activeOrderId); }
    catch (err) { showError(err); }
  }

  const displayName = sessionMode === "user" && user ? user.name : "Demo User";
  const displaySub = sessionMode === "user" && user ? user.email : "Isolated Demo Session";
  const avatarInitial = displayName.slice(0, 1).toUpperCase();
  const dishQtyInCart = (dishId: string) => cart.items.find((i) => i.dish_id === dishId)?.quantity || 0;
  const latestStatus = orderEvents.length ? orderEvents[orderEvents.length - 1].status : activeOrderId ? "PLACED" : "";
  const isCancelled = latestStatus === "CANCELLED";
  const activeStepIdx = ORDER_STEPS.findIndex((s) => s.key === latestStatus);
  const progressPct = activeStepIdx <= 0 ? 0 : (activeStepIdx / (ORDER_STEPS.length - 1)) * 100;
  const etaMins = cart.eta_minutes || selectedRest?.eta_minutes || 25;
  const headlineStatus = isCancelled
    ? "Order cancelled"
    : latestStatus === "DELIVERED"
    ? "Delivered"
    : latestStatus === "OUT_FOR_DELIVERY"
    ? `Out for delivery · Arriving in ~${Math.max(5, Math.round(etaMins * 0.4))} mins`
    : latestStatus === "PREPARING"
    ? `Preparing your order · ~${etaMins} mins`
    : latestStatus === "ACCEPTED"
    ? `Restaurant accepted · ~${etaMins} mins`
    : latestStatus === "PLACED"
    ? `Order placed · Confirming with kitchen`
    : "No active order yet";
  const preparingCount = latestStatus === "PLACED" || latestStatus === "ACCEPTED" || latestStatus === "PREPARING" ? 1 : 0;
  const outCount = latestStatus === "OUT_FOR_DELIVERY" ? 1 : 0;

  if (booting) return <div className="boot-screen">Loading Twiggy Genie…</div>;

  if (!token) {
    return (
      <div className="auth-page">
        <div className="auth-shell">
          <div>
            <div className="brand-row">
              <div className="brand-mark">T</div>
              <div>
                <h1 className="auth-title">Twiggy Genie</h1>
                <div className="brand-sub">AI Food Delivery · Remote MCP</div>
              </div>
            </div>
            <p className="auth-pitch">
              Order food naturally with chat or browse live menus — protected by code-enforced
              diet & allergen guardrails and real-time delivery tracking.
            </p>
            <div className="feature-list">
              <div className="feature-card">
                <div className="feature-dot">✓</div>
                <div><strong>Hard guardrails in code:</strong> blocks allergens, diet mismatches, closed restaurants, and orders over ₹2,000 without confirmation.</div>
              </div>
              <div className="feature-card">
                <div className="feature-dot">⚡</div>
                <div><strong>8-tool Remote MCP server:</strong> every chat action streams live tool calls and latencies.</div>
              </div>
              <div className="feature-card">
                <div className="feature-dot">📦</div>
                <div><strong>Live SSE tracking:</strong> Amazon-style step tracker updating in real time.</div>
              </div>
            </div>
          </div>

          <div className="auth-card">
            <div className="auth-tabs">
              <button type="button" className={`auth-tab ${authMode === "login" ? "active" : ""}`} onClick={() => { setAuthMode("login"); setErrors({}); }}>Log In</button>
              <button type="button" className={`auth-tab ${authMode === "signup" ? "active" : ""}`} onClick={() => { setAuthMode("signup"); setErrors({}); }}>Sign Up</button>
            </div>
            {errors.form && <div className="alert-error">{errors.form}</div>}
            <form onSubmit={handleAuthSubmit} noValidate className="form-stack">
              {authMode === "signup" && (
                <div className="form-grid-2">
                  <div className="field">
                    <label>First Name <span className="req">*</span></label>
                    <input type="text" autoComplete="given-name" value={firstName} onChange={(e) => setFirstName(e.target.value)}
                      onBlur={() => setErrors((p) => ({ ...p, firstName: validateName(firstName, "First name", true) }))}
                      placeholder="e.g. Dinesh" className={`input ${errors.firstName ? "invalid" : ""}`} />
                    {errors.firstName && <p className="field-error">{errors.firstName}</p>}
                  </div>
                  <div className="field">
                    <label>Last Name <span className="opt">(optional)</span></label>
                    <input type="text" autoComplete="family-name" value={lastName} onChange={(e) => setLastName(e.target.value)}
                      onBlur={() => setErrors((p) => ({ ...p, lastName: validateName(lastName, "Last name", false) }))}
                      placeholder="e.g. Kumar" className={`input ${errors.lastName ? "invalid" : ""}`} />
                    {errors.lastName && <p className="field-error">{errors.lastName}</p>}
                  </div>
                </div>
              )}
              <div className="field">
                <label>Email</label>
                <input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)}
                  onBlur={() => {
                    const clean = email.trim().toLowerCase();
                    setErrors((p) => ({ ...p, email: clean && !EMAIL_RE.test(clean) ? "Enter a valid email address." : undefined }));
                  }}
                  placeholder="you@example.com" className={`input ${errors.email ? "invalid" : ""}`} />
                {errors.email && <p className="field-error">{errors.email}</p>}
              </div>
              <div className="field">
                <label>Password</label>
                <div className="pw-wrap">
                  <input type={showPassword ? "text" : "password"} autoComplete={authMode === "signup" ? "new-password" : "current-password"}
                    value={password} onChange={(e) => setPassword(e.target.value)}
                    placeholder={authMode === "signup" ? "Min 8 chars, letter + number" : "Enter password"}
                    className={`input ${errors.password ? "invalid" : ""}`} />
                  <button type="button" className="pw-toggle" onClick={() => setShowPassword((v) => !v)}>{showPassword ? "Hide" : "Show"}</button>
                </div>
                {errors.password && <p className="field-error">{errors.password}</p>}
                {authMode === "signup" && (
                  <div className="pw-checks">
                    <span className={pwHasLen ? "ok" : ""}>{pwHasLen ? "✓" : "○"} 8+ chars</span>
                    <span className={pwHasLetter ? "ok" : ""}>{pwHasLetter ? "✓" : "○"} 1 letter</span>
                    <span className={pwHasNumber ? "ok" : ""}>{pwHasNumber ? "✓" : "○"} 1 number</span>
                  </div>
                )}
              </div>
              {authMode === "signup" && (
                <div className="field">
                  <label>Confirm Password</label>
                  <div className="pw-wrap">
                    <input type={showConfirmPassword ? "text" : "password"} autoComplete="new-password"
                      value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)}
                      placeholder="Re-enter password" className={`input ${errors.confirmPassword ? "invalid" : ""}`} />
                    <button type="button" className="pw-toggle" onClick={() => setShowConfirmPassword((v) => !v)}>{showConfirmPassword ? "Hide" : "Show"}</button>
                  </div>
                  {errors.confirmPassword && <p className="field-error">{errors.confirmPassword}</p>}
                </div>
              )}
              <button type="submit" className="btn-primary" disabled={authLoading || demoLoading}>
                {authLoading ? (authMode === "signup" ? "Creating account…" : "Signing in…") : authMode === "signup" ? "Create Account" : "Log In"}
              </button>
            </form>
            <div className="divider">or</div>
            <button type="button" className="btn-secondary" style={{ width: "100%" }} disabled={demoLoading || authLoading} onClick={() => void handleStartDemo()}>
              {demoLoading ? "Starting Demo Session…" : "Try Demo (No Sign Up)"}
            </button>
            <p className="auth-foot">Creates a fresh isolated session via /api/eval/token</p>
          </div>
        </div>
      </div>
    );
  }

  const trackingWidget = (
    <div className="card amz-card">
      <div className="amz-head">
        <div>
          <div className={`amz-headline ${isCancelled ? "cancelled" : latestStatus === "DELIVERED" ? "delivered" : ""}`}>
            {headlineStatus}
          </div>
          <div className="amz-sub">
            {activeOrderId ? (
              <>Order <strong>#{activeOrderId.slice(0, 8)}</strong> · Delivering to <strong>{address}</strong></>
            ) : (
              <>Add a dish and place an order to track every step live to <strong>{address}</strong>.</>
            )}
          </div>
        </div>
        {activeOrderId && latestStatus !== "DELIVERED" && !isCancelled && (
          <button className="btn-ghost" onClick={() => void handleCancelOrder()}>Cancel Order</button>
        )}
      </div>
      <div className="amz-bar-wrap">
        <div className="amz-track">
          <div className={`amz-track-fill ${isCancelled ? "cancelled" : ""}`} style={{ width: `${isCancelled ? 100 : progressPct}%` }} />
        </div>
        <div className="amz-steps">
          {ORDER_STEPS.map((s, idx) => {
            const done = !isCancelled && activeStepIdx >= idx;
            const current = !isCancelled && activeStepIdx === idx;
            return (
              <div key={s.key} className="amz-step">
                <div className={`amz-node ${done ? "done" : ""} ${current ? "current" : ""}`}>{done ? "✓" : ""}</div>
                <span className={`amz-step-label ${current ? "current" : done ? "done" : ""}`}>{s.label}</span>
              </div>
            );
          })}
        </div>
      </div>
      {orderEvents.length > 0 && (
        <div className="amz-history">
          {[...orderEvents].reverse().map((ev, idx) => (
            <div key={ev.id} className="amz-hist-row">
              <div className="amz-hist-rail">
                <span className={`amz-hist-dot ${idx === 0 ? "latest" : ""}`} />
                {idx < orderEvents.length - 1 && <span className="amz-hist-line" />}
              </div>
              <div className="amz-hist-body">
                <div className="amz-hist-title">
                  <span>{ev.status.replace(/_/g, " ")}</span>
                  <span className="amz-hist-time">{formatTime(ev.timestamp)}</span>
                </div>
                <div className="amz-hist-note">{ev.note}</div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );

  const navItems: { id: NavTab; icon: string; label: string }[] = [
    { id: "home", icon: "🏠", label: "Home" },
    { id: "chat", icon: "✨", label: "Genie Chat" },
    { id: "restaurants", icon: "🍽️", label: "Restaurants" },
    { id: "tracking", icon: "📦", label: "Orders & Tracking" },
  ];

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-brand">
          <button
            className="sidebar-burger"
            onClick={() => setSidebarOpen((o) => !o)}
            title={sidebarOpen ? "Collapse sidebar" : "Expand sidebar"}
          >
            ☰
          </button>
          <div className="brand-mark sm">T</div>
          <div>
            <div className="topbar-brand-name">Twiggy Genie</div>
            <div className="brand-sub">Remote MCP</div>
          </div>
        </div>

        <div className="topbar-right">
          <select className="select-pill" value={dietOption} onChange={(e) => handleDietChange(e.target.value as DietOption)}>
            <option value="veg">Veg</option>
            <option value="vegan">Vegan</option>
            <option value="jain">Jain</option>
            <option value="eggetarian">Eggetarian</option>
            <option value="nonveg">Non-Veg</option>
          </select>
          <select className="select-pill" value={profile.city} onChange={(e) => { const c = e.target.value; setAddress(`Central ${c}`); void applyProfile({ ...profile, city: c }); }}>
            {CITIES.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>

          {/* Top-right Avatar Dropdown Menu */}
          <div className="profile-menu-wrap" ref={menuRef}>
            <button className="avatar-trigger" onClick={() => setProfileMenuOpen((v) => !v)}>
              <div className="avatar-circle">{avatarInitial}</div>
              <span className="avatar-name">{displayName}</span>
              <span className="caret">▾</span>
            </button>

            {profileMenuOpen && (
              <div className="profile-dropdown">
                <div className="dropdown-head">
                  <div className="dropdown-name">{displayName}</div>
                  <div className="dropdown-sub">{displaySub}</div>
                </div>
                <div className="dropdown-divider" />
                {sessionMode === "demo" && (
                  <button className="dropdown-item" onClick={() => void handleStartDemo()}>
                    🔄 New Demo Session
                  </button>
                )}
                <button className="dropdown-item" onClick={() => { setProfileMenuOpen(false); setTab("tracking"); }}>
                  📦 Orders & Tracking
                </button>
                <div className="dropdown-divider" />
                <button className="dropdown-item danger" onClick={requestLogout}>
                  ⎋ {sessionMode === "demo" ? "Exit Demo / Sign In" : "Log Out"}
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      <div className={`workspace ${sidebarOpen ? "sidebar-expanded" : "sidebar-collapsed"}`}>
        {/* Retractable Dashboard Sidebar */}
        <aside className={`sidebar-panel ${sidebarOpen ? "open" : "collapsed"}`}>
          <div className="sidebar-top">
            <div className="sidebar-section-head">
              {sidebarOpen && <span className="sidebar-label">MENU</span>}
              <button
                className="collapse-btn"
                onClick={() => setSidebarOpen((o) => !o)}
                title={sidebarOpen ? "Collapse" : "Expand"}
              >
                {sidebarOpen ? "◀" : "▶"}
              </button>
            </div>

            <nav className="sidebar-nav">
              {navItems.map((item) => (
                <button
                  key={item.id}
                  className={`sidebar-item ${tab === item.id ? "active" : ""}`}
                  onClick={() => setTab(item.id)}
                  title={!sidebarOpen ? item.label : undefined}
                >
                  <span className="sidebar-icon">{item.icon}</span>
                  {sidebarOpen && <span className="sidebar-text">{item.label}</span>}
                </button>
              ))}
            </nav>
          </div>

          <div className="sidebar-bottom">
            {sidebarOpen ? (
              <div className="sidebar-user-card">
                <div className="avatar-circle">{avatarInitial}</div>
                <div className="sidebar-user-meta">
                  <div className="sidebar-user-name">{displayName}</div>
                  <div className="sidebar-user-sub">{profile.city} · {dietOption}</div>
                </div>
              </div>
            ) : (
              <div className="avatar-circle" style={{ margin: "0 auto 10px" }} title={displayName}>
                {avatarInitial}
              </div>
            )}

            <button
              className="sidebar-item logout"
              onClick={requestLogout}
              title={sessionMode === "demo" ? "Exit Demo / Sign In" : "Log Out"}
            >
              <span className="sidebar-icon">⎋</span>
              {sidebarOpen && (
                <span className="sidebar-text">
                  {sessionMode === "demo" ? "Exit Demo" : "Log Out"}
                </span>
              )}
            </button>
          </div>
        </aside>

        <main className="main-col">
          {toast && <div className="alert-error" style={{ marginBottom: 0 }}>{toast}</div>}
          <div className="search-row">
            <form className="search-box" onSubmit={handleSearchRestaurants}>
              <span>🔍</span>
              <input value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)} placeholder="Search restaurants or dishes..." />
              <button type="submit" className="btn-add">Search</button>
            </form>
            <div className="gps-box">
              <span>📍</span>
              <input value={address} onChange={(e) => setAddress(e.target.value)} placeholder="Delivery address" />
              <button type="button" className="btn-ghost" disabled={locating} onClick={handleUseGps}>{locating ? "…" : "GPS"}</button>
            </div>
          </div>

          <div className="chip-bar">
            <span className="chip-label">Allergens to block:</span>
            {ALLERGEN_OPTIONS.map((a) => {
              const blocked = profile.allergens.includes(a);
              return (
                <button key={a} onClick={() => toggleAllergen(a)} className={`allergen-chip ${blocked ? "blocked" : ""}`}>
                  {blocked ? `× ${a}` : `+ ${a}`}
                </button>
              );
            })}
          </div>

          {tab === "home" && (
            <>
              <div className="kpi-grid">
                <div className="kpi-card">
                  <div><div className="kpi-num">{String(preparingCount).padStart(2, "0")}</div><div className="kpi-label">Preparing</div><div className="kpi-sub">Active kitchen orders</div></div>
                  <div className="kpi-icon">🍕</div>
                </div>
                <div className="kpi-card">
                  <div><div className="kpi-num">{String(outCount).padStart(2, "0")}</div><div className="kpi-label">Out for Delivery</div><div className="kpi-sub">Live SSE tracked</div></div>
                  <div className="kpi-icon">🛵</div>
                </div>
                <div className="kpi-card">
                  <div><div className="kpi-num">{String(completedCount).padStart(2, "0")}</div><div className="kpi-label">Delivered</div><div className="kpi-sub">Completed orders</div></div>
                  <div className="kpi-icon">🛍️</div>
                </div>
              </div>
              {trackingWidget}
              <div className="card">
                <div className="card-head">
                  <h3 className="card-title">Popular Safe Restaurants</h3>
                  <button className="btn-add" onClick={() => setTab("chat")}>✨ Ask Genie</button>
                </div>
                <div className="items-grid">
                  {restaurants.map((r) => (
                    <div key={r.id} className="item-card">
                      <div>
                        <div className="item-top"><span className="rating-tag"><span className="rating-star">★</span> {r.rating}</span><span>~{r.eta_minutes} min</span></div>
                        <div className="item-art" style={{ marginTop: 8 }}>{cuisineEmoji(r.cuisine)}</div>
                        <p className="item-name" style={{ marginTop: 10 }}>{r.name}</p>
                        <div className="item-meta">{r.cuisine} · {r.compatible_dish_count} safe dishes</div>
                      </div>
                      <div className="item-foot">
                        <span className="item-price">From ₹{r.min_compatible_price}</span>
                        <button className="btn-add" onClick={() => void openRestaurant(r)}>Menu</button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}

          {tab === "chat" && (
            <div className="card chat-card">
              <div className="chat-head">
                <div className="card-title">✨ Twiggy Genie Assistant</div>
                <div className="status-online">● Connected to /mcp</div>
              </div>
              <div className="chat-scroll">
                {messages.map((m) => (
                  <div key={m.id} className={`msg-row ${m.role}`}>
                    <div className="msg-bubble">{m.role === "assistant" ? renderChatText(m.content || "…") : m.content}</div>
                    {m.trace.length > 0 && (
                      <div className="trace-row">
                        {m.trace.map((t, idx) => {
                          const isFallback = t.tool === "llm_fallback";
                          const cls = isFallback ? "fallback" : t.event === "guardrail_blocked" ? "blocked" : t.event === "tool_result" ? "result" : "start";
                          const prefix = isFallback ? "⚠ " : t.event === "guardrail_blocked" ? "⊘ " : t.event === "tool_result" ? "✓ " : "→ ";
                          return <span key={idx} className={`trace-pill ${cls}`}>{prefix}{t.tool}{t.latency_ms !== undefined ? ` (${t.latency_ms}ms)` : ""}</span>;
                        })}
                      </div>
                    )}
                  </div>
                ))}
                <div ref={chatEndRef} />
              </div>
              <div className="prompt-strip">
                {(memoryHint ? [memoryHint, ...QUICK_PROMPTS] : QUICK_PROMPTS).map((p) => (
                  <button key={p} className="prompt-chip" onClick={() => void sendMessage(p)}>{p}</button>
                ))}
              </div>
              <form className="chat-form" onSubmit={(e) => { e.preventDefault(); void sendMessage(input); }}>
                <input className="input" value={input} onChange={(e) => setInput(e.target.value)} placeholder='Ask e.g. "spicy under 300 in 30 minutes" or "show my cart"' />
                <button type="submit" className="btn-primary" disabled={sending}>{sending ? "…" : "Send"}</button>
              </form>
            </div>
          )}

          {tab === "restaurants" && (
            <div className="card">
              {selectedRest ? (
                <div>
                  <div className="card-head">
                    <div>
                      <button className="btn-ghost" style={{ marginBottom: 8 }} onClick={() => setSelectedRest(null)}>← All Restaurants</button>
                      <h3 className="card-title">{selectedRest.name}</h3>
                      <div className="item-meta">{selectedRest.cuisine} · ★{selectedRest.rating} · ~{selectedRest.eta_minutes} min</div>
                    </div>
                  </div>
                  <div className="items-grid">
                    {menuDishes.map((d) => {
                      const qty = dishQtyInCart(d.id);
                      return (
                        <div key={d.id} className="item-card">
                          <div>
                            <div className="item-top"><span className="rating-tag"><span className="rating-star">★</span> {d.rating}</span><span>{d.veg_type}</span></div>
                            <div className="item-art" style={{ marginTop: 8 }}>{cuisineEmoji(selectedRest.cuisine)}</div>
                            <p className="item-name" style={{ marginTop: 10 }}>{d.name}</p>
                            <div className="item-meta">{d.allergens.length > 0 ? `Allergens: ${d.allergens.join(", ")}` : "Allergen-free"}</div>
                            {!d.is_safe_for_user && <div className="field-error">Blocked by profile guardrails</div>}
                          </div>
                          <div className="item-foot">
                            <span className="item-price">₹{d.price}</span>
                            {qty > 0 ? (
                              <div className="qty-stepper">
                                <button onClick={() => void handleQtyChange(d.id, qty - 1)}>−</button>
                                <span>{qty}</span>
                                <button onClick={() => void handleQtyChange(d.id, qty + 1)}>+</button>
                              </div>
                            ) : (
                              <button className="btn-add" disabled={!d.is_safe_for_user} onClick={() => void handleAddDish(d)}>+ Add</button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : (
                <div>
                  <div className="card-head"><h3 className="card-title">Safe Restaurants ({restaurants.length})</h3></div>
                  <div className="items-grid">
                    {restaurants.map((r) => (
                      <div key={r.id} className="item-card">
                        <div>
                          <div className="item-top"><span className="rating-tag"><span className="rating-star">★</span> {r.rating}</span><span>~{r.eta_minutes} min</span></div>
                          <div className="item-art" style={{ marginTop: 8 }}>{cuisineEmoji(r.cuisine)}</div>
                          <p className="item-name" style={{ marginTop: 10 }}>{r.name}</p>
                          <div className="item-meta">{r.cuisine} · {r.compatible_dish_count} safe dishes</div>
                        </div>
                        <div className="item-foot">
                          <span className="item-price">From ₹{r.min_compatible_price}</span>
                          <button className="btn-add" onClick={() => void openRestaurant(r)}>Menu</button>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === "tracking" && trackingWidget}
        </main>

        <aside className="right-col">
          <div className="card">
            <div className="card-head">
              <h3 className="card-title">🛒 Live Cart ({cart.item_count})</h3>
              {cart.items.length > 0 && <button className="btn-ghost" onClick={() => void handleClearCart()}>Clear</button>}
            </div>
            <div className="deliver-pill" style={{ marginBottom: 12 }}>Deliver to: <strong>{address}</strong></div>
            {cart.items.length === 0 ? (
              <p className="muted-text">Your cart is empty. Add dishes from Restaurants or ask Genie.</p>
            ) : (
              <div className="order-box">
                <div style={{ fontSize: 12, fontWeight: 700 }}>{cart.restaurant_name}</div>
                {cart.items.map((item) => (
                  <div key={item.dish_id} className="order-item">
                    <div>
                      <div style={{ fontWeight: 600 }}>{item.name}</div>
                      <div className="item-meta">{item.quantity}x · ₹{item.unit_price}</div>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <div className="qty-stepper">
                        <button onClick={() => void handleQtyChange(item.dish_id, item.quantity - 1)}>−</button>
                        <span>{item.quantity}</span>
                        <button onClick={() => void handleQtyChange(item.dish_id, item.quantity + 1)}>+</button>
                      </div>
                      <strong style={{ minWidth: 42, textAlign: "right" }}>₹{item.subtotal}</strong>
                    </div>
                  </div>
                ))}
                <div style={{ borderTop: "1px solid var(--border)", paddingTop: 8, display: "flex", justifyContent: "space-between", fontSize: 14, fontWeight: 800 }}>
                  <span>Total (~{cart.eta_minutes}m)</span>
                  <span>₹{cart.total_amount}</span>
                </div>
                {!preview ? (
                  <button className="btn-primary" onClick={() => void handlePreviewOrder()}>Preview Order</button>
                ) : (
                  <div className="preview-box">
                    <strong>Confirm #{preview.confirmation_id.slice(0, 8)}</strong>
                    {preview.requires_high_value_confirm && (
                      <label style={{ display: "flex", gap: 6, fontSize: 11 }}>
                        <input type="checkbox" checked={highValAck} onChange={(e) => setHighValAck(e.target.checked)} />
                        Over ₹2,000 — I confirm placing this order.
                      </label>
                    )}
                    <button className="btn-primary" disabled={preview.requires_high_value_confirm && !highValAck} onClick={() => void handlePlaceOrder()}>
                      Confirm & Place Order
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="card">
            <div className="card-head">
              <h3 className="card-title">Recent Order Updates</h3>
              {activeOrderId && <button className="btn-ghost" onClick={() => void handleCancelOrder()}>Cancel</button>}
            </div>
            {orderEvents.length === 0 ? (
              <p className="muted-text">Place an order to watch live SSE status updates stream here.</p>
            ) : (
              <div className="timeline">
                {orderEvents.map((ev) => (
                  <div key={ev.id} className="timeline-item">
                    <div className="timeline-status">{ev.status.replace(/_/g, " ")}</div>
                    <div className="timeline-note">{ev.note}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </aside>
      </div>

      {/* Logout Confirmation Modal */}
      {logoutModalOpen && (
        <div className="modal-backdrop" onClick={() => setLogoutModalOpen(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 className="modal-title">
              {sessionMode === "demo" ? "Exit Demo Session?" : "Log out of Twiggy Genie?"}
            </h3>
            <p className="modal-text">
              {sessionMode === "demo"
                ? "Your demo cart and session will be cleared and you’ll return to the sign-in page."
                : "You’ll be returned to the sign-in page. Your account and preferences stay saved."}
            </p>
            <div className="modal-actions">
              <button className="btn-ghost" onClick={() => setLogoutModalOpen(false)}>Cancel</button>
              <button className="btn-danger" onClick={performLogout}>
                {sessionMode === "demo" ? "Exit Demo" : "Log Out"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
