import { useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { Bell, ChevronLeft, ChevronRight, ShoppingBag, LogOut, Menu, Moon, Search, Sun, Store } from 'lucide-react';
import { menuGroups } from '../config/menu';
import { useAuth } from '../auth/AuthProvider';
import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';
const roleLabel: Record<string, string> = { admin: 'Quản trị viên', product: 'Sản phẩm', marketing: 'Marketing' };
const storefrontUrl = window.location.hostname.endsWith('.trycloudflare.com')
  ? '/shop'
  : import.meta.env.VITE_STOREFRONT_URL || 'http://localhost:8000/shop';
export function Layout() {
  const { me, signOut, can } = useAuth(); const [collapsed, setCollapsed] = useState(() => window.matchMedia('(max-width: 980px)').matches); const [mobile, setMobile] = useState(false);
  const [days, setDays] = useState(30); const [dark, setDark] = useState(false); const [profile, setProfile] = useState(false);
  const navigate = useNavigate(); const location = useLocation();
  const { data: alerts = [] } = useQuery({ queryKey: ['alerts'], queryFn: api.alerts, enabled: can('alerts:view'), retry: 1 });
  const title = menuGroups.flatMap(g => g.items).find(i => i.path === location.pathname)?.label ?? 'Tổng quan';
  const endSession = async () => { await signOut(); navigate('/login'); };
  return <div className={`app-shell ${dark ? 'dark' : ''}`}>
    <aside className={`sidebar ${collapsed ? 'collapsed' : ''} ${mobile ? 'mobile-open' : ''}`}>
      <div className="brand"><span className="brand-mark"><ShoppingBag size={21}/></span><span className="brand-name">Mộc<span>Analytics</span></span><button className="icon-button collapse-btn" aria-label="Thu gọn menu" onClick={() => setCollapsed(!collapsed)}>{collapsed ? <ChevronRight size={17}/> : <ChevronLeft size={17}/>}</button></div>
      <div className="workspace-tag">CỔNG QUẢN TRỊ</div>
      <nav className="side-nav">{menuGroups.map(group => {
        const items = group.items.filter(item => can(item.permission));
        if (!items.length) return null;
        return <section key={group.title} className="nav-group"><div className="nav-heading">{group.title}</div>{items.map(item => <NavLink key={item.path} to={item.path} aria-label={item.label} title={collapsed ? item.label : undefined} onClick={() => setMobile(false)} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}><item.icon size={18}/><span>{item.label}</span></NavLink>)}</section>;
      })}</nav>
      <div className="sidebar-bottom"><div className="user-card"><div className="avatar">{me?.username.slice(0,1).toUpperCase()}</div><div className="user-card-text"><strong>{me?.username}</strong><small>{me && roleLabel[me.role]}</small></div><button className="icon-button" onClick={endSession} title="Đăng xuất"><LogOut size={16}/></button></div></div>
    </aside>
    {mobile && <button className="scrim" aria-label="Đóng menu" onClick={() => setMobile(false)}/>}
    <main className="main-area"><header className="topbar"><button className="icon-button mobile-menu" onClick={() => setMobile(true)} aria-label="Mở menu"><Menu size={20}/></button><div className="breadcrumb"><span>Mộc Analytics</span><b>/</b><strong>{title}</strong></div><div className="top-actions"><a className="button secondary site-switch" href={storefrontUrl} aria-label="Chuyển sang site bán hàng" title="Chuyển sang site bán hàng"><Store size={15}/><span>Site bán hàng</span></a><label className="search-box"><Search size={16}/><input placeholder="Tìm chức năng..." aria-label="Tìm chức năng" onKeyDown={e => { if (e.key === 'Enter') { const q = e.currentTarget.value.toLowerCase(); const target = menuGroups.flatMap(g => g.items).find(i => can(i.permission) && i.label.toLowerCase().includes(q)); if (target) navigate(target.path); } }}/></label><select aria-label="Khoảng thời gian" value={days} onChange={e => setDays(Number(e.target.value))}><option value={7}>7 ngày</option><option value={14}>14 ngày</option><option value={30}>30 ngày</option><option value={60}>60 ngày</option></select><button className="icon-button notification-button" aria-label={`${alerts.length} cảnh báo`} onClick={() => navigate('/alerts')}><Bell size={18}/>{alerts.length > 0 && <i>{alerts.length > 9 ? '9+' : alerts.length}</i>}</button><button className="icon-button" aria-label="Đổi giao diện sáng tối" onClick={() => setDark(!dark)}>{dark ? <Sun size={18}/> : <Moon size={18}/>}</button><div className="profile-wrap"><button className="profile-button" onClick={() => setProfile(!profile)}><span className="avatar small">{me?.username.slice(0,1).toUpperCase()}</span><span className="profile-name">{me?.username}</span></button>{profile && <div className="profile-menu"><span className="role-badge">{me && roleLabel[me.role]}</span><button onClick={endSession}><LogOut size={15}/> Đăng xuất</button></div>}</div></div></header><div className="page-content"><Outlet context={{ days }}/></div></main>
  </div>;
}
