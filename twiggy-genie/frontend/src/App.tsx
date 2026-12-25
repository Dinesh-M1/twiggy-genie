import React, { useEffect, useRef, useState } from "react";
import {
  CartSnapshot,
  OrderEventItem,
  TraceEvent,
  fetchCart,
  mintDemoToken,
  streamChat,
  subscribeOrderEvents,
} from "./api";

type ChatMsg = {
  id: string;
  role: "user" | "assistant";
  content: string;
  trace: TraceEvent[];
};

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
  const [token, setToken] = useState<string>("");
  const [profile, setProfile] = useState({
    diet: "veg" as "veg" | "jain" | "eggetarian" | "nonveg",
    allergens: ["peanut"],
    city: "Bengaluru",
    budget: 400,
  });
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [cart, setCart] = useState<CartSnapshot>(EMPTY_CART);
  const [activeOrderId, setActiveOrderId] = useState<string | null>(null);
  const [orderEvents, setOrderEvents] = useState<OrderEventItem[]>([]);
  const lastEventIdRef = useRef(0);

  async function startSession() {
    const data = await mintDemoToken(profile);
    setToken(data.token);
    setMessages([]);
    setOrderEvents([]);
    setActiveOrderId(null);
    lastEventIdRef.current = 0;
    const c = await fetchCart(data.token);
    setCart(c);
  }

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

  async function handleSend(e: React.FormEvent) {
    e.preventDefault();
    if (!token || !input.trim() || sending) return;
    const userText = input.trim();
    setInput("");
    setSending(true);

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
              m.id === asstId ? { ...m, trace: [...m.trace, { event, ...(data as object) } as TraceEvent] } : m
            )
          );
        } else if (event === "cart_updated") {
          setCart(data as unknown as CartSnapshot);
        }
      });
    } finally {
      setSending(false);
    }
  }

  return (
    <div style={{ fontFamily: "system-ui, sans-serif", maxWidth: 1120, margin: "0 auto", padding: 16 }}>
      <header style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
        <h2 style={{ margin: 0 }}>Twiggy Genie</h2>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <select
            value={profile.diet}
            onChange={(e) => setProfile({ ...profile, diet: e.target.value as typeof profile.diet })}
          >
            <option value="veg">veg</option>
            <option value="jain">jain</option>
            <option value="eggetarian">eggetarian</option>
            <option value="nonveg">nonveg</option>
          </select>
          <select
            value={profile.city}
            onChange={(e) => setProfile({ ...profile, city: e.target.value })}
          >
            {["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"].map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
          <button onClick={startSession}>
            {token ? "New Eval Session" : "Start Session"}
          </button>
        </div>
      </header>

      <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr", gap: 16 }}>
        {/* Chat + Visible Tool Trace (G1) */}
        <section style={{ border: "1px solid #ddd", borderRadius: 10, padding: 14, minHeight: 500, display: "flex", flexDirection: "column" }}>
          <div style={{ flex: 1, overflowY: "auto", marginBottom: 12 }}>
            {!token && <p style={{ color: "#666" }}>Click <b>Start Session</b> to mint an isolated user token and connect to <code>/mcp</code>.</p>}
            {messages.map((m) => (
              <div key={m.id} style={{ marginBottom: 12, textAlign: m.role === "user" ? "right" : "left" }}>
                <div
                  style={{
                    display: "inline-block",
                    padding: "8px 12px",
                    borderRadius: 10,
                    background: m.role === "user" ? "#ffede2" : "#f5f5f5",
                    maxWidth: "85%",
                    whiteSpace: "pre-wrap",
                    textAlign: "left",
                  }}
                >
                  {m.content || (sending && m.role === "assistant" ? "Thinking…" : "")}
                </div>
                {m.trace.length > 0 && (
                  <div style={{ marginTop: 6, display: "flex", flexWrap: "wrap", gap: 6 }}>
                    {m.trace.map((t, idx) => (
                      <span
                        key={idx}
                        style={{
                          fontSize: 12,
                          padding: "2px 8px",
                          borderRadius: 999,
                          background:
                            t.event === "guardrail_blocked"
                              ? "#fde8e8"
                              : t.event === "tool_result"
                              ? "#e6f6ec"
                              : "#eef2ff",
                          color:
                            t.event === "guardrail_blocked"
                              ? "#9b1c1c"
                              : t.event === "tool_result"
                              ? "#03543f"
                              : "#3730a3",
                        }}
                      >
                        {t.event === "tool_start" && `→ ${t.tool}`}
                        {t.event === "tool_result" && `✓ ${t.tool} (${t.latency_ms}ms)`}
                        {t.event === "guardrail_blocked" && `🛡 ${t.code}`}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>

          <form onSubmit={handleSend} style={{ display: "flex", gap: 8 }}>
            <input
              style={{ flex: 1, padding: "10px 12px", borderRadius: 8, border: "1px solid #ccc" }}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder='Try: "spicy under 300 in 30 minutes"'
              disabled={!token || sending}
            />
            <button type="submit" disabled={!token || sending}>Send</button>
          </form>
        </section>

        {/* Live Cart + Order Timeline (G3) */}
        <aside style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <div style={{ border: "1px solid #ddd", borderRadius: 10, padding: 14 }}>
            <h3 style={{ marginTop: 0 }}>Live Cart</h3>
            {cart.items.length === 0 ? (
              <p style={{ color: "#666", margin: 0 }}>Cart is empty.</p>
            ) : (
              <>
                <p style={{ margin: "0 0 8px", fontWeight: 600 }}>{cart.restaurant_name}</p>
                {cart.items.map((item) => (
                  <div key={item.dish_id} style={{ display: "flex", justifyContent: "space-between", fontSize: 14, marginBottom: 4 }}>
                    <span>{item.quantity}× {item.name}</span>
                    <span>₹{item.subtotal}</span>
                  </div>
                ))}
                <hr />
                <div style={{ display: "flex", justifyContent: "space-between", fontWeight: 700 }}>
                  <span>Total</span>
                  <span>₹{cart.total_amount}</span>
                </div>
                <div style={{ fontSize: 12, color: "#666", marginTop: 4 }}>ETA ~{cart.eta_minutes} min</div>
              </>
            )}
          </div>

          <div style={{ border: "1px solid #ddd", borderRadius: 10, padding: 14 }}>
            <h3 style={{ marginTop: 0 }}>Live Order Timeline</h3>
            {orderEvents.length === 0 ? (
              <p style={{ color: "#666", margin: 0 }}>Place an order to stream live status updates.</p>
            ) : (
              <ol style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
                {orderEvents.map((ev) => (
                  <li key={ev.id} style={{ marginBottom: 6 }}>
                    <b>{ev.status}</b> — {ev.note}
                  </li>
                ))}
              </ol>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
