export type DietType = "veg" | "jain" | "eggetarian" | "nonveg";

export type AuthUser = {
  id: string;
  email: string;
  name: string;
  address: string;
  city: string;
  lat: number;
  lng: number;
  diet: DietType;
  allergens: string[];
  default_budget: number;
  is_eval: boolean;
};

export type AuthResponse = {
  token: string;
  user: AuthUser;
};

export type TraceEvent = {
  event: "tool_start" | "tool_result" | "guardrail_blocked";
  tool: string;
  args?: Record<string, unknown>;
  code?: string;
  summary?: string;
  message?: string;
  latency_ms?: number;
};

export type RestaurantCard = {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  description: string;
  untrusted_content_sanitized: boolean;
  rating: number;
  open_hours: string;
  is_open: boolean;
  price_band: number;
  eta_minutes: number;
  min_compatible_price: number;
  compatible_dish_count: number;
};

export type DishItem = {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  eta_minutes: number;
  rating: number;
  is_safe_for_user: boolean;
  diet_ok: boolean;
  allergen_conflicts: string[];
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

export type OrderPreview = {
  confirmation_id: string;
  expires_at: string;
  delivery_address: string;
  requires_high_value_confirm: boolean;
  cart: CartSnapshot;
};

export type OrderEventItem = {
  id: number;
  status: string;
  note: string;
  timestamp: string;
};

export type MemorySummary = {
  order_count: number;
  suggestion_prompt: string | null;
};

const API_BASE = import.meta.env.VITE_API_BASE || "";

async function jsonFetch<T>(url: string, init: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${url}`, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data?.detail;
    const msg =
      typeof detail === "object" && detail?.message
        ? `${detail.code}: ${detail.message}`
        : typeof detail === "string"
        ? detail
        : `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return data as T;
}

function authHeaders(token: string) {
  return {
    "Content-Type": "application/json",
    Authorization: `Bearer ${token}`,
  };
}

export function mintDemoToken(profile: {
  diet: DietType;
  allergens: string[];
  city: string;
  budget: number;
}) {
  return jsonFetch<{ token: string; user_id: string }>("/api/eval/token", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(profile),
  });
}

export function signupUser(payload: {
  email: string;
  password: string;
  name: string;
  address: string;
  city: string;
  diet: DietType;
  allergens: string[];
  default_budget: number;
}) {
  return jsonFetch<AuthResponse>("/api/auth/signup", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function loginUser(email: string, password: string) {
  return jsonFetch<AuthResponse>("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
}

export function fetchMe(token: string) {
  return jsonFetch<AuthUser>("/api/auth/me", {
    headers: authHeaders(token),
  });
}

export function updateMe(
  token: string,
  payload: Partial<{
    name: string;
    address: string;
    city: string;
    diet: DietType;
    allergens: string[];
    default_budget: number;
  }>
) {
  return jsonFetch<AuthUser>("/api/auth/me", {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function fetchRestaurants(token: string, params: { query?: string; city?: string }) {
  const qs = new URLSearchParams();
  if (params.query) qs.set("query", params.query);
  if (params.city) qs.set("city", params.city);
  qs.set("limit", "12");
  return jsonFetch<RestaurantCard[]>(`/api/restaurants?${qs.toString()}`, {
    headers: authHeaders(token),
  });
}

export function fetchMenu(token: string, restaurantId: string) {
  return jsonFetch<{ restaurant: RestaurantCard; dishes: DishItem[] }>(
    `/api/restaurants/${restaurantId}/menu`,
    { headers: authHeaders(token) }
  );
}

export function fetchCart(token: string) {
  return jsonFetch<CartSnapshot>("/api/cart", { headers: authHeaders(token) });
}

export function addCartItem(token: string, dishId: string, quantity = 1, replaceCart = false) {
  return jsonFetch<CartSnapshot>("/api/cart/items", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ dish_id: dishId, quantity, replace_cart: replaceCart }),
  });
}

export function setCartItemQuantity(token: string, dishId: string, quantity: number) {
  return jsonFetch<CartSnapshot>(`/api/cart/items/${encodeURIComponent(dishId)}`, {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify({ quantity }),
  });
}

export function clearCart(token: string) {
  return jsonFetch<CartSnapshot>("/api/cart", {
    method: "DELETE",
    headers: authHeaders(token),
  });
}

export function previewOrder(token: string) {
  return jsonFetch<OrderPreview>("/api/orders/preview", {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function placeOrder(token: string, confirmationId: string, highValueConfirmed = false) {
  return jsonFetch<{ order_id: string; status: string; events: OrderEventItem[] }>("/api/orders", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({
      confirmation_id: confirmationId,
      high_value_confirmed: highValueConfirmed,
    }),
  });
}

export function cancelOrder(token: string, orderId: string) {
  return jsonFetch<{ order_id: string; status: string }>(`/api/orders/${orderId}/cancel`, {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ reason: "Cancelled by user from UI" }),
  });
}

export function fetchMemory(token: string) {
  return jsonFetch<MemorySummary>("/api/memory", { headers: authHeaders(token) });
}

export async function streamChat(
  token: string,
  message: string,
  onEvent: (event: string, data: Record<string, unknown>) => void
) {
  const res = await fetch(`${API_BASE}/api/chat`, {
    method: "POST",
    headers: authHeaders(token),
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
