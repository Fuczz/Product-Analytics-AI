const BASE = import.meta.env.VITE_API_URL ?? 'http://localhost:8000';
export type Role = 'admin' | 'product' | 'marketing';
export type Me = { username: string; role: string; permissions: string[]; scope: { type: string } };
export type Overview = { totals: { events: number; active_users: number; sessions: number; orders:number; revenue:number }; daily: { day: string; dau: number; events: number; product_views:number; add_to_cart:number; purchases:number }[] };
export type FunnelStep = { step: string; label: string; sessions:number; users: number; conv_from_prev: number; conv_from_start: number };
export type Retention = { cohorts: string[]; weeks: number[]; matrix: (number | null)[][]; sizes: number[] };
export type Segment = { segment: string; customers:number; users: number; pct: number; avg_recency_days: number; avg_orders:number; avg_revenue:number; avg_sessions: number; avg_learning_actions: number };
export type Alert = { created_at: string; metric: string; day: string; value: number; baseline: number; zscore: number; message: string };
export type AppRole = { name: string; permissions: string[]; system: boolean };
export type AuditLog = { created_at: string; actor: string; action: string; target: string; result: string; ip: string };

const token = () => sessionStorage.getItem('token') ?? localStorage.getItem('token');
export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (token()) headers.set('Authorization', `Bearer ${token()}`);
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  let response: Response;
  try { response = await fetch(`${BASE}${path}`, { ...init, headers }); }
  catch { throw new Error('Không thể kết nối API. Hãy kiểm tra backend và thử lại.'); }
  if (response.status === 401) { window.dispatchEvent(new Event('auth:expired')); throw new Error('Phiên đăng nhập đã hết hạn.'); }
  if (response.status === 403) throw new Error('Bạn không có quyền truy cập chức năng này.');
  if (!response.ok) {
    let msg = `Yêu cầu thất bại (${response.status})`;
    try { msg = (await response.json()).detail ?? msg; } catch { /* no JSON body */ }
    throw new Error(msg);
  }
  return response.status === 204 ? undefined as T : response.json() as Promise<T>;
}
export const api = {
  login: (username: string, password: string) => request<{ token: string; role: string }>('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
  me: () => request<Me>('/auth/me'),
  logout: () => request<{ ok: boolean }>('/auth/logout', { method: 'POST' }),
  overview: (days: number) => request<Overview>(`/analytics/overview?days=${days}`),
  funnel: (days: number, role?: string) => request<FunnelStep[]>(`/analytics/funnel?days=${days}${role ? `&role=${role}` : ''}`),
  retention: () => request<Retention>('/analytics/retention'),
  segments: () => request<Segment[]>('/analytics/segments'),
  journey: () => request<{ source: string; target: string; count: number }[]>('/analytics/journey'),
  alerts: () => request<Alert[]>('/alerts'),
  insight: (days: number) => request<any>(`/ai/insights?days=${days}`),
  brief: (days: number, step?: string) => request<any>(`/ai/ab-brief?days=${days}${step ? `&step=${step}` : ''}`, { method: 'POST' }),
  users: () => request<{ username: string; role: string }[]>('/admin/users'),
  createUser: (body: { username: string; password: string; role: string }) => request('/admin/users', { method: 'POST', body: JSON.stringify(body) }),
  updateUser: (username: string, role: string) => request(`/admin/users/${encodeURIComponent(username)}?role=${encodeURIComponent(role)}`, { method: 'PATCH' }),
  checkAlerts: () => request<{ triggered: Alert[] }>('/alerts/check', { method: 'POST' }),
  permissions: () => request<string[]>('/admin/permissions'),
  roles: () => request<AppRole[]>('/admin/roles'),
  createRole: (name: string, permissions: string[]) => request('/admin/roles', { method: 'POST', body: JSON.stringify({ name, permissions }) }),
  updateRole: (name: string, permissions: string[]) => request(`/admin/roles/${encodeURIComponent(name)}`, { method: 'PATCH', body: JSON.stringify({ name, permissions }) }),
  deleteRole: (name: string) => request(`/admin/roles/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  auditLogs: () => request<AuditLog[]>('/admin/audit-logs'),
  settings: () => request<Record<string, unknown>>('/admin/settings'),
  saveSettings: (values: Record<string, unknown>) => request('/admin/settings', { method: 'PUT', body: JSON.stringify(values) }),
  commerceProducts: () => request<any[]>('/commerce/admin/products'),
  commerceCategories: () => request<{category_id:number;name:string;slug:string}[]>('/commerce/categories'),
  createCommerceProduct: (body:any) => request('/commerce/admin/products',{method:'POST',body:JSON.stringify(body)}),
  updateCommerceProduct: (id:string,body:any) => request(`/commerce/admin/products/${encodeURIComponent(id)}`,{method:'PUT',body:JSON.stringify(body)}),
  commerceOrders: () => request<any[]>('/commerce/admin/orders'),
  updateCommerceOrder: (id:string,body:any) => request(`/commerce/admin/orders/${encodeURIComponent(id)}`,{method:'PATCH',body:JSON.stringify(body)}),
  commerceCustomers: () => request<any[]>('/commerce/admin/customers'),
};
