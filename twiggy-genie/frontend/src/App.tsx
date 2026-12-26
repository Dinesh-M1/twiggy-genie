import React, { useEffect, useRef, useState } from "react";
import {
  CartSnapshot,
  DietType,
  DishItem,
  OrderEventItem,
  OrderPreview,
  RestaurantCard,
  TraceEvent,
  addCartItem,
  cancelOrder,
  clearCart,
  fetchCart,
  fetchMemory,
  fetchMenu,
  fetchRestaurants,
  loginUser,
  mintDemoToken,
  placeOrder,
  previewOrder,
  setCartItemQuantity,
  signupUser,
  streamChat,
  subscribeOrderEvents,
  updateMe,
} from "./api";

type ChatMsg = {
  id: string;
  role: "user" | "assistant";
  content: string;
  trace: TraceEvent[];
};

const ALLERGEN_OPTIONS = ["peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish"];
const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const CITY_COORDS: Record<string, [number, number]> = {
  Bengaluru: [12.97146, 77.5877],
  Chennai: [13.08131, 80.28217],
  Delhi: [28.61817, 77.20768],
  Hyderabad: [17.39148, 78.48703],
  Mumbai: [19.07072, 72.8796],
  Pune: [18.52122, 73.86615],
};

function nearestCity(lat: number, lng: number): string {
  let best = "Bengaluru";
  let bestDist = Infinity;
  for (const [city, [clat, clng]] of Object.entries(CITY_COORDS)) {
    const d = (lat - clat) ** 2 + (lng - clng) ** 2;
    if (d < bestDist) {
      bestDist = d;
      best = city;
    }
  }
  return best;
}

function renderBold(line: string) {
  const parts = line.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, i) =>
    part.startsWith("**") && part.endsWith("**") ? (
      <strong key={i}>{part.slice(2, -2)}</strong>
    ) : (
      <React.Fragment key={i}>{part}</React.Fragment>
    )
  );
}

function renderChatText(text: string) {
  return text.split("\n").map((line, i) => {
    const clean = line.trimStart();
    if (clean.startsWith("### ")) {
      return (
        <div key={i} style={{ fontWeight: 700, marginTop: 8, marginBottom: 2 }}>
          {renderBold(clean.slice(4))}
        </div>
      );
    }
    return <div key={i}>{clean ? renderBold(line) : "\u00A0"}</div>;
  });
}

const QUICK_PROMPTS = [
  "spicy under 300 in 30 minutes",
  "show my cart",
  "order my usual",
  "something nice",
];

const EMPTY_CART: CartSnapshot = {
  restaurant_id: null,
  restaurant_name: null,
  items: [],
  total_amount: 0,
  eta_minutes: 0,
  item_count: 0,
  cart_hash: null,
};

export default function App() {
  const [token, setToken] = useState("");
  const [tab, setTab] = useState<"chat" | "explore">("chat");
  const [profile, setProfile] = useState<{
    diet: DietType;
    allergens: string[];
    city: string;
    budget: number;
  }>({
    diet: "veg",
    allergens: ["peanut"],
    city: "Bengaluru",
    budget: 500,
  });
  const [address, setAddress] = useState("Central Bengaluru");
  const [locating, setLocating] = useState(false);

  // Auth modal state (M1)
  const [authOpen, setAuthOpen] = useState(false);
  const [authMode, setAuthMode] = useState<"login" | "signup">("login");
  const [authEmail, setAuthEmail] = useState("");
  const [authPass, setAuthPass] = useState("");
  const [authName, setAuthName] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [signedInUser, setSignedInUser] = useState<string | null>(null);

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

  const lastEventIdRef = useRef(0);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  function showError(err: unknown) {
    const msg = err instanceof Error ? err.message : String(err);
    setToast(msg);
    setTimeout(() => setToast(""), 5000);
  }

  async function hydrateSession(
    activeToken: string,
    activeProfile: typeof profile,
    label?: string
  ) {
    setToken(activeToken);
    setMessages([
      {
        id: "welcome",
        role: "assistant",
        content: `${label ? `Welcome back, ${label}! ` : ""}Session ready for ${activeProfile.city} (${activeProfile.diet}${
          activeProfile.allergens.length
            ? `, no ${activeProfile.allergens.join(", ")}`
            : ""
        }). Chat with me or switch to Explore Restaurants to browse menus directly.`,
        trace: [],
      },
    ]);
    setCart(EMPTY_CART);
    setPreview(null);
    setHighValAck(false);
    setActiveOrderId(null);
    setOrderEvents([]);
    setSelectedRest(null);
    setMenuDishes([]);
    lastEventIdRef.current = 0;

    const [c, rs, mem] = await Promise.all([
      fetchCart(activeToken),
      fetchRestaurants(activeToken, { city: activeProfile.city }),
      fetchMemory(activeToken),
    ]);
    setCart(c);
    setRestaurants(rs);
    setMemoryHint(mem.suggestion_prompt);
  }

  async function startSession(overrideProfile = profile) {
    try {
      setSignedInUser(null);
      const data = await mintDemoToken(overrideProfile);
      await hydrateSession(data.token, overrideProfile);
    } catch (e) {
      showError(e);
    }
  }

  async function handleAuthSubmit(e: React.FormEvent) {
    e.preventDefault();
    setAuthBusy(true);
    try {
      const res =
        authMode === "login"
          ? await loginUser(authEmail, authPass)
          : await signupUser({
              email: authEmail,
              password: authPass,
              name: authName.trim() || "Foodie",
              address: address.trim() || `Central ${profile.city}`,
              city: profile.city,
              diet: profile.diet,
              allergens: profile.allergens,
              default_budget: profile.budget,
            });
      const nextProfile = {
        diet: res.user.diet,
        allergens: res.user.allergens,
        city: res.user.city,
        budget: res.user.default_budget,
      };
      setProfile(nextProfile);
      setAddress(res.user.address || `Central ${res.user.city}`);
      setSignedInUser(res.user.name || res.user.email);
      setAuthOpen(false);
      setAuthPass("");
      setToast("");
      await hydrateSession(res.token, nextProfile, res.user.name || res.user.email);
    } catch (err) {
      showError(err);
    } finally {
      setAuthBusy(false);
    }
  }

  function handleLogout() {
    setSignedInUser(null);
    setToken("");
    setMessages([]);
    setRestaurants([]);
    setSelectedRest(null);
    setMenuDishes([]);
    setCart(EMPTY_CART);
    setPreview(null);
    setActiveOrderId(null);
    setOrderEvents([]);
    setMemoryHint(null);
    lastEventIdRef.current = 0;
  }

  async function applyProfile(next: typeof profile, nextAddress?: string) {
    setProfile(next);
    if (nextAddress !== undefined) setAddress(nextAddress);
    try {
      let activeToken = token;
      if (signedInUser && token) {
        await updateMe(token, {
          diet: next.diet,
          allergens: next.allergens,
          city: next.city,
          default_budget: next.budget,
          ...(nextAddress !== undefined ? { address: nextAddress } : {}),
        });
      } else {
        const data = await mintDemoToken(next);
        activeToken = data.token;
        setToken(activeToken);
      }

      const rs = await fetchRestaurants(activeToken, { city: next.city });
      setRestaurants(rs);
      if (selectedRest) {
        const menu = await fetchMenu(activeToken, selectedRest.id);
        setSelectedRest(menu.restaurant);
        setMenuDishes(menu.dishes);
      }
      if (!signedInUser) {
        setCart(EMPTY_CART);
        setPreview(null);
        setHighValAck(false);
      }
    } catch (err) {
      showError(err);
    }
  }

  function handleUseGPS() {
    if (!navigator.geolocation) {
      showError("GPS isn't supported in this browser.");
      return;
    }
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const { latitude, longitude } = pos.coords;
        const city = nearestCity(latitude, longitude);
        const gpsAddr = `GPS (${latitude.toFixed(4)}, ${longitude.toFixed(4)}) · ${city}`;
        await applyProfile({ ...profile, city }, gpsAddr);
        setLocating(false);
      },
      (err) => {
        setLocating(false);
        showError(`Location access denied: ${err.message}`);
      },
      { enableHighAccuracy: true, timeout: 8000 }
    );
  }

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  useEffect(() => {
    if (!token || !activeOrderId) return;
    const ac = new AbortController();
    subscribeOrderEvents(
      token,
      activeOrderId,
      lastEventIdRef.current,
      (id, ev) => {
        if (id > lastEventIdRef.current) lastEventIdRef.current = id;
        setOrderEvents((prev) => (prev.some((p) => p.id === id) ? prev : [...prev, ev]));
      },
      ac.signal
    ).catch(() => {});
    return () => ac.abort();
  }, [token, activeOrderId]);

  function toggleAllergen(name: string) {
    const exists = profile.allergens.includes(name);
    const next = {
      ...profile,
      allergens: exists
        ? profile.allergens.filter((a) => a !== name)
        : [...profile.allergens, name],
    };
    void applyProfile(next);
  }

  async function sendMessage(text: string) {
    if (!token || !text.trim() || sending) return;
    const userText = text.trim();
    setInput("");
    setSending(true);
    setTab("chat");

    const asstId = `a-${Date.now()}`;
    setMessages((prev) => [
      ...prev,
      { id: `u-${Date.now()}`, role: "user", content: userText, trace: [] },
      { id: asstId, role: "assistant", content: "", trace: [] },
    ]);

    try {
      await streamChat(token, userText, (event, data) => {
        if (event === "text_delta") {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === asstId ? { ...m, content: m.content + String(data.text || "") } : m
            )
          );
        } else if (
          event === "tool_start" ||
          event === "tool_result" ||
          event === "guardrail_blocked"
        ) {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === asstId
                ? { ...m, trace: [...m.trace, { event, ...(data as object) } as TraceEvent] }
                : m
            )
          );
        } else if (event === "cart_updated") {
          setCart(data as unknown as CartSnapshot);
          setPreview(null);
        }
      });
    } catch (e) {
      showError(e);
    } finally {
      setSending(false);
    }
  }

  async function handleSearchRestaurants(e?: React.FormEvent) {
    e?.preventDefault();
    if (!token) return;
    try {
      const rs = await fetchRestaurants(token, { query: searchQuery, city: profile.city });
      setRestaurants(rs);
      setSelectedRest(null);
    } catch (err) {
      showError(err);
    }
  }

  async function openRestaurant(rest: RestaurantCard) {
    if (!token) return;
    try {
      const data = await fetchMenu(token, rest.id);
      setSelectedRest(data.restaurant);
      setMenuDishes(data.dishes);
    } catch (err) {
      showError(err);
    }
  }

  async function handleAddDish(dish: DishItem) {
    if (!token) return;
    const differentRest =
      cart.restaurant_id && cart.restaurant_id !== dish.restaurant_id;
    if (differentRest) {
      const ok = window.confirm(
        `Your cart has items from ${cart.restaurant_name}. Clear it and add ${dish.name}?`
      );
      if (!ok) return;
    }
    try {
      const updated = await addCartItem(token, dish.id, 1, Boolean(differentRest));
      setCart(updated);
      setPreview(null);
      setToast("");
    } catch (err) {
      showError(err);
    }
  }

  async function handleChangeCartQuantity(dishId: string, quantity: number) {
    if (!token) return;
    try {
      const updated = await setCartItemQuantity(token, dishId, quantity);
      setCart(updated);
      setPreview(null);
    } catch (err) {
      showError(err);
    }
  }

  async function handleIncrementCartItem(dishId: string) {
    if (!token) return;
    try {
      const updated = await addCartItem(token, dishId, 1);
      setCart(updated);
      setPreview(null);
    } catch (err) {
      showError(err);
    }
  }

  async function handleClearCart() {
    if (!token) return;
    try {
      const updated = await clearCart(token);
      setCart(updated);
      setPreview(null);
    } catch (err) {
      showError(err);
    }
  }

  async function handlePreviewOrder() {
    if (!token) return;
    try {
      const p = await previewOrder(token);
      setPreview(p);
      setHighValAck(false);
    } catch (err) {
      showError(err);
    }
  }

  async function handlePlaceOrder() {
    if (!token || !preview) return;
    try {
      const placed = await placeOrder(token, preview.confirmation_id, highValAck);
      setPreview(null);
      setHighValAck(false);
      setCart(EMPTY_CART);
      setActiveOrderId(placed.order_id);
      setOrderEvents(placed.events || []);
      lastEventIdRef.current = 0;
      const mem = await fetchMemory(token);
      setMemoryHint(mem.suggestion_prompt);
    } catch (err) {
      showError(err);
    }
  }

  async function handleCancelOrder() {
    if (!token || !activeOrderId) return;
    try {
      await cancelOrder(token, activeOrderId);
    } catch (err) {
      showError(err);
    }
  }

  const latestStatus = orderEvents[orderEvents.length - 1]?.status;
  const canCancel = latestStatus === "PLACED" || latestStatus === "ACCEPTED";
  const dietSelectValue =
    profile.diet === "veg" &&
    profile.allergens.includes("dairy") &&
    profile.allergens.includes("egg")
      ? "vegan"
      : profile.diet;

  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-logo">T</div>
            <div>
              <div className="brand-title">Twiggy Genie</div>
              <div className="brand-sub">AI Food Delivery · Remote MCP</div>
            </div>
          </div>

          <div className="profile-controls">
            <select
              className="control-select"
              value={dietSelectValue}
              onChange={(e) => {
                const v = e.target.value;
                if (v === "vegan") {
                  const merged = Array.from(new Set([...profile.allergens, "dairy", "egg"]));
                  void applyProfile({ ...profile, diet: "veg", allergens: merged });
                } else {
                  void applyProfile({ ...profile, diet: v as DietType });
                }
              }}
            >
              <option value="veg">🟢 Veg</option>
              <option value="vegan">🌱 Vegan</option>
              <option value="jain">🌿 Jain</option>
              <option value="eggetarian">🟡 Eggetarian</option>
              <option value="nonveg">🔴 Non-Veg</option>
            </select>

            <select
              className="control-select"
              value={profile.city}
              onChange={(e) => void applyProfile({ ...profile, city: e.target.value })}
            >
              {CITIES.map((c) => (
                <option key={c} value={c}>
                  📍 {c}
                </option>
              ))}
            </select>

            {signedInUser ? (
              <button className="btn-outline" onClick={handleLogout}>
                👤 {signedInUser} · Log Out
              </button>
            ) : (
              <button className="btn-outline" onClick={() => setAuthOpen(true)}>
                Sign In
              </button>
            )}

            <button className="btn-primary" onClick={() => startSession()}>
              {token ? "New Demo Session" : "Start Ordering"}
            </button>
          </div>

          <div style={{ flex: "1 1 100%", display: "flex", gap: 8, flexWrap: "wrap" }}>
            <input
              className="chat-input"
              style={{ flex: 1, minWidth: 200, padding: "8px 12px", fontSize: 13 }}
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              placeholder="Enter delivery address (e.g., Indiranagar 100ft Rd)"
            />
            <button className="btn-outline" onClick={handleUseGPS} disabled={locating}>
              {locating ? "Locating…" : "📍 Use GPS"}
            </button>
          </div>
        </div>
      </header>

      <main className="shell">
        <section>
          <div className="allergen-row">
            <span className="allergen-label">Allergens to block:</span>
            {ALLERGEN_OPTIONS.map((a) => (
              <button
                key={a}
                className={`chip ${profile.allergens.includes(a) ? "selected" : ""}`}
                onClick={() => toggleAllergen(a)}
              >
                {profile.allergens.includes(a) ? `✕ ${a}` : `+ ${a}`}
              </button>
            ))}
          </div>

          {toast && <div className="toast">🛡 {toast}</div>}

          <div className="tab-bar">
            <button
              className={`tab-btn ${tab === "chat" ? "active" : ""}`}
              onClick={() => setTab("chat")}
            >
              Genie AI Chat
            </button>
            <button
              className={`tab-btn ${tab === "explore" ? "active" : ""}`}
              onClick={() => setTab("explore")}
            >
              Explore Restaurants ({restaurants.length})
            </button>
          </div>

          {tab === "chat" ? (
            <div className="card chat-panel">
              <div className="chat-header">
                <span className="chat-title">Twiggy Genie Assistant</span>
                <span className="chat-status">
                  {token ? "● Connected to /mcp" : "○ Start a session"}
                </span>
              </div>

              <div className="chat-body">
                {!token && (
                  <div className="empty-state">
                    <strong>Sign In</strong> to save your profile and order history, or click{" "}
                    <strong>Start Ordering</strong> for an instant demo session.
                  </div>
                )}

                {messages.map((m) => (
                  <div key={m.id} className={`bubble-row ${m.role}`}>
                    <div className={`bubble ${m.role}`}>
                      {m.content
                        ? m.role === "assistant"
                          ? renderChatText(m.content)
                          : m.content
                        : sending && m.role === "assistant"
                        ? "Thinking…"
                        : ""}
                    </div>
                    {m.trace.length > 0 && (
                      <div className="trace-row">
                        {m.trace.map((t, idx) => (
                          <span key={idx} className={`trace-pill ${t.event}`}>
                            {t.event === "tool_start" && `→ ${t.tool}`}
                            {t.event === "tool_result" && `✓ ${t.tool} (${t.latency_ms}ms)`}
                            {t.event === "guardrail_blocked" && `🛡 ${t.code}`}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
                <div ref={chatEndRef} />
              </div>

              {token && (
                <div className="quick-prompts">
                  {memoryHint && (
                    <button className="quick-btn" onClick={() => sendMessage("order my usual")}>
                      {memoryHint}
                    </button>
                  )}
                  {QUICK_PROMPTS.map((q) => (
                    <button key={q} className="quick-btn" onClick={() => sendMessage(q)}>
                      {q}
                    </button>
                  ))}
                </div>
              )}

              <form
                className="chat-input-row"
                onSubmit={(e) => {
                  e.preventDefault();
                  sendMessage(input);
                }}
              >
                <input
                  className="chat-input"
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  placeholder='Ask e.g. "spicy under 300 in 30 minutes" or "show my cart"'
                  disabled={!token || sending}
                />
                <button className="btn-primary" type="submit" disabled={!token || sending}>
                  Send
                </button>
              </form>
            </div>
          ) : selectedRest ? (
            <div className="card menu-panel">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div>
                  <h3 style={{ margin: "0 0 4px" }}>{selectedRest.name}</h3>
                  <div style={{ fontSize: 13, color: "#686b78" }}>
                    {selectedRest.cuisine} · ★ {selectedRest.rating} · {selectedRest.open_hours}
                  </div>
                </div>
                <button className="btn-outline" onClick={() => setSelectedRest(null)}>
                  ← Back
                </button>
              </div>
              {selectedRest.untrusted_content_sanitized && (
                <div className="preview-box">
                  🛡 Untrusted prompt-injection text in this restaurant's description was automatically stripped.
                </div>
              )}
              <div style={{ marginTop: 12 }}>
                {menuDishes.map((d) => {
                  const qty = cart.items.find((i) => i.dish_id === d.id)?.quantity || 0;
                  return (
                    <div key={d.id} className="dish-row">
                      <div>
                        <div style={{ fontWeight: 700, fontSize: 14 }}>
                          <span className={`diet-square ${d.veg_type}`} />
                          {d.name}
                          {d.jain_friendly && (
                            <span className="safe-tag" style={{ marginLeft: 8 }}>
                              Jain
                            </span>
                          )}
                        </div>
                        <div style={{ fontSize: 12, color: "#686b78", marginTop: 3 }}>
                          ₹{d.price} · ~{d.eta_minutes} min · Spice {d.spice_level}/5
                          {d.allergens.length > 0 && ` · Contains: ${d.allergens.join(", ")}`}
                        </div>
                      </div>
                      {qty > 0 ? (
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <button
                            className="btn-outline"
                            style={{ padding: "2px 8px", fontSize: 14 }}
                            aria-label={`Remove one ${d.name}`}
                            onClick={() => handleChangeCartQuantity(d.id, qty - 1)}
                          >
                            −
                          </button>
                          <strong>{qty}</strong>
                          <button
                            className="btn-outline"
                            style={{ padding: "2px 8px", fontSize: 14 }}
                            aria-label={`Add one ${d.name}`}
                            disabled={!d.is_safe_for_user}
                            onClick={() => handleAddDish(d)}
                          >
                            +
                          </button>
                        </div>
                      ) : d.is_safe_for_user ? (
                        <button className="btn-add" onClick={() => handleAddDish(d)}>
                          ADD +
                        </button>
                      ) : (
                        <span className="trace-pill guardrail_blocked">
                          Blocked ({!d.diet_ok ? "diet" : d.allergen_conflicts.join(", ")})
                        </span>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          ) : (
            <div>
              <form className="explore-search" onSubmit={handleSearchRestaurants}>
                <input
                  className="chat-input"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder={`Search safe restaurants in ${profile.city}...`}
                  disabled={!token}
                />
                <button className="btn-primary" type="submit" disabled={!token}>
                  Search
                </button>
              </form>

              {!token ? (
                <div className="card empty-state">
                  Click <strong>Start Ordering</strong> or <strong>Sign In</strong> to browse live safe restaurants.
                </div>
              ) : restaurants.length === 0 ? (
                <div className="card empty-state">
                  No open restaurants in {profile.city} matched your current diet &amp; allergen filters.
                </div>
              ) : (
                <div className="restaurant-grid">
                  {restaurants.map((r, i) => (
                    <div key={r.id} className="rest-card" onClick={() => openRestaurant(r)}>
                      <div className={`rest-banner alt-${i % 4}`}>
                        <span className="rating-badge">★ {r.rating}</span>
                        <span style={{ fontSize: 12, fontWeight: 700, opacity: 0.95 }}>
                          {r.eta_minutes} mins · From ₹{r.min_compatible_price}
                        </span>
                      </div>
                      <div className="rest-body">
                        <h4 className="rest-name">{r.name}</h4>
                        <p className="rest-meta">
                          {r.cuisine} · {r.city}
                        </p>
                        <span className="safe-tag">
                          {r.compatible_dish_count} safe dishes
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </section>

        <aside className="sidebar">
          <div className="card sidebar-card">
            <div className="sidebar-title">
              <span>Live Cart</span>
              {cart.items.length > 0 && (
                <button className="btn-outline" style={{ padding: "4px 9px", fontSize: 11 }} onClick={handleClearCart}>
                  Clear
                </button>
              )}
            </div>

            {cart.items.length === 0 ? (
              <div className="empty-state" style={{ padding: "14px 4px" }}>
                Your cart is empty. Add dishes from Explore or ask Genie.
              </div>
            ) : (
              <>
                <div style={{ fontSize: 13, fontWeight: 700, color: "#fc8019", marginBottom: 6 }}>
                  {cart.restaurant_name}
                </div>
                {cart.items.map((item) => (
                  <div key={item.dish_id} className="cart-item">
                    <span style={{ flex: 1, minWidth: 0 }}>{item.name}</span>
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <button
                        className="btn-outline"
                        style={{ padding: "2px 8px", fontSize: 14 }}
                        aria-label={`Remove one ${item.name}`}
                        onClick={() => handleChangeCartQuantity(item.dish_id, item.quantity - 1)}
                      >
                        −
                      </button>
                      <strong>{item.quantity}</strong>
                      <button
                        className="btn-outline"
                        style={{ padding: "2px 8px", fontSize: 14 }}
                        aria-label={`Add one ${item.name}`}
                        onClick={() => handleIncrementCartItem(item.dish_id)}
                      >
                        +
                      </button>
                    </div>
                    <span style={{ minWidth: 46, textAlign: "right" }}>₹{item.subtotal}</span>
                  </div>
                ))}
                <div className="cart-total">
                  <span>To Pay</span>
                  <span>₹{cart.total_amount}</span>
                </div>
                <div style={{ fontSize: 12, color: "#686b78", marginTop: 4 }}>
                  Estimated delivery: ~{cart.eta_minutes} mins
                </div>
                <div style={{ fontSize: 12, color: "#686b78", marginTop: 2 }}>
                  <strong>Deliver to:</strong> {address}
                </div>

                {!preview ? (
                  <button
                    className="btn-primary"
                    style={{ width: "100%", marginTop: 12 }}
                    onClick={handlePreviewOrder}
                  >
                    Preview Order
                  </button>
                ) : (
                  <div className="preview-box">
                    <div style={{ fontWeight: 800, marginBottom: 4 }}>Confirm Order</div>
                    <div>ID: <code>{preview.confirmation_id.slice(0, 14)}…</code></div>
                    <div>Deliver to: {address || preview.delivery_address}</div>
                    {preview.requires_high_value_confirm && (
                      <label style={{ display: "flex", gap: 6, marginTop: 8, fontWeight: 700, color: "#9a3412" }}>
                        <input
                          type="checkbox"
                          checked={highValAck}
                          onChange={(e) => setHighValAck(e.target.checked)}
                        />
                        Confirm order above ₹2,000
                      </label>
                    )}
                    <button
                      className="btn-primary"
                      style={{ width: "100%", marginTop: 10 }}
                      disabled={preview.requires_high_value_confirm && !highValAck}
                      onClick={handlePlaceOrder}
                    >
                      Place Order · ₹{cart.total_amount}
                    </button>
                  </div>
                )}
              </>
            )}
          </div>

          <div className="card sidebar-card">
            <div className="sidebar-title">
              <span>Live Order Tracker</span>
              {canCancel && (
                <button className="btn-outline" style={{ padding: "4px 9px", fontSize: 11 }} onClick={handleCancelOrder}>
                  Cancel
                </button>
              )}
            </div>

            {orderEvents.length === 0 ? (
              <div className="empty-state" style={{ padding: "14px 4px" }}>
                Place an order to watch live status updates stream in real time.
              </div>
            ) : (
              <div>
                {orderEvents.map((ev) => (
                  <div key={ev.id} className="timeline-step">
                    <span
                      className={`timeline-dot ${
                        ev.status === "DELIVERED"
                          ? "done"
                          : ev.status === "CANCELLED"
                          ? "cancelled"
                          : ""
                      }`}
                    />
                    <div style={{ fontSize: 13 }}>
                      <div style={{ fontWeight: 800 }}>{ev.status.replaceAll("_", " ")}</div>
                      <div style={{ color: "#686b78", fontSize: 12 }}>{ev.note}</div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </aside>
      </main>

      {authOpen && (
        <div
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0,0,0,0.45)",
            display: "grid",
            placeItems: "center",
            zIndex: 50,
            padding: 16,
          }}
          onClick={() => setAuthOpen(false)}
        >
          <form
            className="card"
            style={{ width: "100%", maxWidth: 380, padding: 22, display: "grid", gap: 10 }}
            onClick={(e) => e.stopPropagation()}
            onSubmit={handleAuthSubmit}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h3 style={{ margin: 0 }}>
                {authMode === "login" ? "Log in to Twiggy Genie" : "Create your account"}
              </h3>
              <button
                type="button"
                className="btn-outline"
                style={{ padding: "2px 8px", fontSize: 12 }}
                onClick={() => setAuthOpen(false)}
              >
                ✕
              </button>
            </div>

            {authMode === "signup" && (
              <input
                className="chat-input"
                placeholder="Full name"
                value={authName}
                onChange={(e) => setAuthName(e.target.value)}
                required
              />
            )}
            <input
              className="chat-input"
              type="email"
              placeholder="Email address"
              value={authEmail}
              onChange={(e) => setAuthEmail(e.target.value)}
              required
            />
            <input
              className="chat-input"
              type="password"
              placeholder="Password (min 6 chars)"
              value={authPass}
              onChange={(e) => setAuthPass(e.target.value)}
              minLength={6}
              required
            />

            <button className="btn-primary" type="submit" disabled={authBusy}>
              {authBusy ? "Please wait…" : authMode === "login" ? "Log In" : "Sign Up"}
            </button>
            <button
              type="button"
              className="btn-outline"
              onClick={() => setAuthMode(authMode === "login" ? "signup" : "login")}
            >
              {authMode === "login" ? "Need an account? Sign Up" : "Have an account? Log In"}
            </button>
          </form>
        </div>
      )}
    </>
  );
}
