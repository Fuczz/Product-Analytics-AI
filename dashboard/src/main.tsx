import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AuthProvider, useAuth } from './auth/AuthProvider';
import { Layout } from './components/Layout';
import { Login } from './pages/Login';
import { Dashboard } from './pages/Dashboard';
import { AIPage, AdminPlaceholder, AlertsPage, AuditPage, FunnelPage, JourneyPage, RetentionPage, RolesPage, SegmentsPage, SettingsPage, TrackingPage, UsersPage } from './pages/FeaturePages';
import { CommerceAdminPage } from './pages/CommerceAdminPage';
import './styles.css';
import './admin.css';

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: 1, refetchOnWindowFocus: false } } });
function Loading() { return <div className="app-loading"><span className="spinner"/> Loading Mộc Analytics…</div>; }
function RequireAuth() { const { me, loading }=useAuth();const location=useLocation();if(loading)return <Loading/>;return me?<Outlet/>:<Navigate to="/login" replace state={{from:location.pathname}}/>; }
function Gate({ permission, children }:{permission:string;children:React.ReactNode}) {const {can}=useAuth();return can(permission)?<>{children}</>:<div className="forbidden"><div className="forbidden-code">403</div><h1>Không có quyền truy cập</h1><p>Chức năng này yêu cầu quyền <code>{permission}</code>.</p><a className="button primary" href="/">Về tổng quan</a></div>;}
function LoginRoute(){const {me,loading}=useAuth();if(loading)return <Loading/>;return me?<Navigate to="/" replace/>:<Login/>;}
function App(){return <Routes><Route path="/login" element={<LoginRoute/>}/><Route element={<RequireAuth/>}><Route element={<Layout/>}>
  <Route index element={<Gate permission="overview:view"><Dashboard/></Gate>}/>
  <Route path="funnel" element={<Gate permission="funnel:view"><FunnelPage/></Gate>}/>
  <Route path="retention" element={<Gate permission="retention:view"><RetentionPage/></Gate>}/>
  <Route path="segments" element={<Gate permission="segments:view"><SegmentsPage/></Gate>}/>
  <Route path="journey" element={<Gate permission="journey:view"><JourneyPage/></Gate>}/>
  <Route path="alerts" element={<Gate permission="alerts:view"><AlertsPage/></Gate>}/>
  <Route path="ai" element={<Gate permission="ai:generate"><AIPage/></Gate>}/>
  <Route path="brief" element={<Gate permission="ab_brief:generate"><AIPage briefOnly/></Gate>}/>
  <Route path="users" element={<Gate permission="users:manage"><UsersPage/></Gate>}/>
  <Route path="roles" element={<Gate permission="roles:manage"><RolesPage/></Gate>}/>
  <Route path="settings" element={<Gate permission="settings:edit"><SettingsPage/></Gate>}/>
  <Route path="tracking" element={<Gate permission="tracking:view"><TrackingPage/></Gate>}/>
  <Route path="audit" element={<Gate permission="audit:view"><AuditPage/></Gate>}/>
  <Route path="commerce" element={<Gate permission="catalog:view"><CommerceAdminPage/></Gate>}/>
  <Route path="*" element={<AdminPlaceholder title="Không tìm thấy trang"/>}/>
</Route></Route></Routes>;}
ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><QueryClientProvider client={queryClient}><BrowserRouter><AuthProvider><App/></AuthProvider></BrowserRouter></QueryClientProvider></React.StrictMode>);
