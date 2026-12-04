const BASE = import.meta.env.VITE_API_URL ?? 'http://localhost:8000';
export type Role = 'admin' | 'product' | 'marketing';
export type Me = { username: string; role: string; permissions: string[]; scope: { type: string } };
export type Overview = { totals: { events: number; active_users: number; sessions: number; orders:number; revenue:number }; daily: { day: string; dau: number; events: number; product_views:number; add_to_cart:number; purchases:number }[] };
export type FunnelStep = { step: string; label: string; sessions:number; users: number; conv_from_prev: number; conv_from_start: number; conv_ci95_from_prev:[number,number]|null; conv_ci95_from_start:[number,number]|null; sample_reliability:'low'|'descriptive'; median_minutes_from_prev:number|null };
export type Retention = { cohorts: string[]; weeks: number[]; matrix: (number | null)[][]; sizes: number[] };
export type Segment = { segment: string; customers:number; users: number; pct: number; avg_recency_days: number; avg_orders:number; avg_revenue:number };
export type Alert = { created_at: string; metric: string; day: string; value: number; baseline: number; zscore: number; message: string };
export type AppRole = { name: string; permissions: string[]; system: boolean };
export type AuditLog = { created_at: string; actor: string; action: string; target: string; result: string; ip: string };

const token = () => sessionStorage.getItem('token') ?? localStorage.getItem('token');
export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (token()) headers.set('Authorization', `Bearer ${token()}`);
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  let response: Response;
  try { response = await fetch(`${BASE}${path}`, { ...init, headers, credentials: 'include' }); }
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
  preferenceSegments: () => request<any[]>('/analytics/segments?mode=preference'),
  searchAnalytics: (days=30) => request<any>(`/analytics/search?days=${days}`),
  journey: () => request<{ source: string; target: string; count: number }[]>('/analytics/journey'),
  alerts: () => request<Alert[]>('/alerts'),
  insight: (days: number, step?: string, mde = 0.1) => request<any>(`/ai/insights?days=${days}&mde=${mde}${step ? `&step=${step}` : ''}`),
  brief: (days: number, step?: string, mde = 0.1) => request<any>(`/ai/ab-brief?days=${days}&mde=${mde}${step ? `&step=${step}` : ''}`, { method: 'POST' }),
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
  commerceEmbeddingStatus: () => request<{active_products:number;embedded_products:number;pending_products:number}>('/commerce/admin/embeddings'),
  commerceMediaStatus: () => request<{cloudinary_configured:boolean;products:number;products_with_four_images:number;active_products_below_four:number}>('/commerce/admin/media/status'),
  testCommerceMediaConnection: () => request<{ok:boolean;message:string}>('/commerce/admin/media/test-connection',{method:'POST'}),
  rebuildCommerceEmbeddings: () => request<{accepted:boolean;pending_products:number}>('/commerce/admin/embeddings/rebuild',{method:'POST'}),
  commerceCategories: () => request<{category_id:number;name:string;slug:string}[]>('/commerce/categories'),
  commerceAdminCategories: () => request<any[]>('/commerce/admin/categories'),
  createCommerceCategory: (body:any) => request('/commerce/admin/categories',{method:'POST',body:JSON.stringify(body)}),
  updateCommerceCategory: (id:number,body:any) => request(`/commerce/admin/categories/${id}`,{method:'PUT',body:JSON.stringify(body)}),
  archiveCommerceCategory: (id:number) => request(`/commerce/admin/categories/${id}`,{method:'DELETE'}),
  commerceAdminBrands: () => request<any[]>('/commerce/admin/brands'),
  createCommerceBrand: (body:any) => request('/commerce/admin/brands',{method:'POST',body:JSON.stringify(body)}),
  updateCommerceBrand: (id:number,body:any) => request(`/commerce/admin/brands/${id}`,{method:'PUT',body:JSON.stringify(body)}),
  archiveCommerceBrand: (id:number) => request(`/commerce/admin/brands/${id}`,{method:'DELETE'}),
  commerceBanners: () => request<any[]>('/commerce/admin/banners'),
  createCommerceBanner: (body:any) => request('/commerce/admin/banners',{method:'POST',body:JSON.stringify(body)}),
  updateCommerceBanner: (id:number,body:any) => request(`/commerce/admin/banners/${id}`,{method:'PUT',body:JSON.stringify(body)}),
  deleteCommerceBanner: (id:number) => request(`/commerce/admin/banners/${id}`,{method:'DELETE'}),
  commerceCoupons: () => request<any[]>('/commerce/admin/coupons'),
  createCommerceCoupon: (body:any) => request('/commerce/admin/coupons',{method:'POST',body:JSON.stringify(body)}),
  updateCommerceCoupon: (id:string,body:any) => request(`/commerce/admin/coupons/${encodeURIComponent(id)}`,{method:'PUT',body:JSON.stringify(body)}),
  deactivateCommerceCoupon: (id:string) => request(`/commerce/admin/coupons/${encodeURIComponent(id)}`,{method:'DELETE'}),
  commerceReviews: () => request<any[]>('/commerce/admin/reviews'),
  moderateCommerceReview: (id:number,active:boolean) => request(`/commerce/admin/reviews/${id}`,{method:'PATCH',body:JSON.stringify({active})}),
  deleteCommerceReview: (id:number) => request(`/commerce/admin/reviews/${id}`,{method:'DELETE'}),
  createCommerceProduct: (body:any) => request('/commerce/admin/products',{method:'POST',body:JSON.stringify(body)}),
  uploadCommerceProductImages: (id:string,files:File[]) => { const body=new FormData(); files.forEach(file=>body.append('files',file)); return request<{uploaded:{url:string;storage_key:string}[];count:number;total_images:number}>(`/commerce/admin/products/${encodeURIComponent(id)}/images/upload`,{method:'POST',body}); },
  updateCommerceProduct: (id:string,body:any) => request(`/commerce/admin/products/${encodeURIComponent(id)}`,{method:'PUT',body:JSON.stringify(body)}),
  commerceOrders: () => request<any[]>('/commerce/admin/orders'),
  updateCommerceOrder: (id:string,body:any) => request(`/commerce/admin/orders/${encodeURIComponent(id)}`,{method:'PATCH',body:JSON.stringify(body)}),
  commerceCustomers: () => request<any[]>('/commerce/admin/customers'),
};
