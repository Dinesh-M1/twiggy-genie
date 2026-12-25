export type TraceEvent = {
  event: "tool_start" | "tool_result" | "guardrail_blocked";
  tool: string;
  args?: Record<string, unknown>;
  code?: string;
  summary?: string;
  message?: string;
  latency_ms?: number;
};

export type CartItem = {
  dish_id: string;
  name: string;
  veg_type: string;
  unit_price: number;
  quantity: number;
  subtotal: number;
};

export type CartSnapshot = {
  restaurant_id: string | null;
  restaurant_name: string | null;
  items: CartItem[];
  total_amount: number;
  eta_minutes: number;
  item_count: number;
  cart_hash: string | null;
};

export type OrderEventItem = {
  id: number;
  status: string;
  note: string;
  timestamp: string;
};

const API_BASE = import.meta.env.VITE_API_BASE || "";

export async function mintDemoToken(profile: {
  diet: "veg" | "jain" | "eggetarian" | "nonveg";
  allergens: string[];
  city: string;
  budget: number;
}) {
  const res = await fetch(`${API_BASE}/api/eval/token`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(profile),
  });
  if (!res.ok) throw new Error("Failed to mint demo token");
  return res.json();
}

export async function fetchCart(token: string): Promise<CartSnapshot> {
  const res = await fetch(`${API_BASE}/api/cart`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) throw new Error("Failed to load cart");
  return res.json();
}

export async function streamChat(
  token: string,
  message: string,
  onEvent: (event: string, data: Record<string, unknown>) => void
) {
  const res = await fetch(`${API_BASE}/api/chat`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({ message }),
  });
  if (!res.ok || !res.body) throw new Error("Chat stream failed");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() || "";

    for (const block of blocks) {
      if (!block.trim() || block.startsWith(":")) continue;
      let event = "message";
      let dataRaw = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        if (line.startsWith("data:")) dataRaw += line.slice(5).trim();
      }
      if (dataRaw) {
        onEvent(event, JSON.parse(dataRaw));
      }
    }
  }
}

export async function subscribeOrderEvents(
  token: string,
  orderId: string,
  lastEventId: number,
  onStatus: (id: number, ev: OrderEventItem) => void,
  signal: AbortSignal
) {
  const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
  if (lastEventId > 0) headers["Last-Event-ID"] = String(lastEventId);

  const res = await fetch(`${API_BASE}/api/orders/${orderId}/events`, { headers, signal });
  if (!res.ok || !res.body) return;

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() || "";

    for (const block of blocks) {
      if (!block.trim() || block.startsWith(":")) continue;
      let id = 0;
      let dataRaw = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("id:")) id = Number(line.slice(3).trim()) || 0;
        if (line.startsWith("data:")) dataRaw += line.slice(5).trim();
      }
      if (dataRaw) {
        const parsed = JSON.parse(dataRaw);
        onStatus(id, { id, ...parsed });
      }
    }
  }
}
