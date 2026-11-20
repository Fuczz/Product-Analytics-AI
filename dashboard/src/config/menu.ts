import type { LucideIcon } from 'lucide-react';
import { Activity, Bell, BookOpenCheck, BrainCircuit, Gauge, GitFork, Layers3, Settings2, ShieldCheck, UsersRound, Waypoints, ScrollText, ShoppingCart } from 'lucide-react';
export type MenuItem = { label: string; path: string; icon: LucideIcon; permission: string };
export const menuGroups: { title: string; items: MenuItem[] }[] = [
  { title: 'PHÂN TÍCH', items: [
    { label: 'Tổng quan', path: '/', icon: Gauge, permission: 'overview:view' },
    { label: 'Funnel chuyển đổi', path: '/funnel', icon: GitFork, permission: 'funnel:view' },
    { label: 'Retention & Cohort', path: '/retention', icon: Layers3, permission: 'retention:view' },
    { label: 'Phân nhóm người dùng', path: '/segments', icon: UsersRound, permission: 'segments:view' },
    { label: 'Hành trình người dùng', path: '/journey', icon: Activity, permission: 'journey:view' },
    { label: 'Cảnh báo bất thường', path: '/alerts', icon: Bell, permission: 'alerts:view' },
  ] },
  { title: 'THƯƠNG MẠI', items: [
    { label: 'Cửa hàng', path: '/commerce', icon: ShoppingCart, permission: 'catalog:view' },
  ] },
  { title: 'AI & THỬ NGHIỆM', items: [
    { label: 'AI Insight', path: '/ai', icon: BrainCircuit, permission: 'ai:generate' },
    { label: 'Brief A/B', path: '/brief', icon: BookOpenCheck, permission: 'ab_brief:generate' },
  ] },
  { title: 'DỮ LIỆU & TÍCH HỢP', items: [
    { label: 'Tracking & SDK', path: '/tracking', icon: Waypoints, permission: 'tracking:view' },
  ] },
  { title: 'QUẢN TRỊ', items: [
    { label: 'Tài khoản', path: '/users', icon: UsersRound, permission: 'users:manage' },
    { label: 'Vai trò & quyền', path: '/roles', icon: ShieldCheck, permission: 'roles:manage' },
    { label: 'Nhật ký hoạt động', path: '/audit', icon: ScrollText, permission: 'audit:view' },
    { label: 'Cài đặt hệ thống', path: '/settings', icon: Settings2, permission: 'settings:edit' },
  ] },
];
