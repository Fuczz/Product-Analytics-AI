"""Navigation definition (port of dashboard/src/config/menu.ts).

``script`` is a file under app_pages/; ``None`` means the page has not been
migrated yet and renders the shared "đang chuyển đổi" placeholder.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MenuItem:
    label: str
    slug: str
    icon: str
    permission: str
    script: str | None = None


MENU: dict[str, list[MenuItem]] = {
    "Phân tích": [
        MenuItem("Tổng quan", "overview", ":material/speed:", "overview:view", "app_pages/overview.py"),
        MenuItem("Funnel chuyển đổi", "funnel", ":material/filter_alt:", "funnel:view", "app_pages/funnel.py"),
        MenuItem("Retention & Cohort", "retention", ":material/layers:", "retention:view", "app_pages/retention.py"),
        MenuItem("Phân nhóm người dùng", "segments", ":material/group:", "segments:view", "app_pages/segments.py"),
        MenuItem("Hành trình người dùng", "journey", ":material/route:", "journey:view", "app_pages/journey.py"),
        MenuItem("Cảnh báo bất thường", "alerts", ":material/notifications:", "alerts:view", "app_pages/alerts.py"),
    ],
    "Thương mại": [
        MenuItem("Cửa hàng", "commerce", ":material/shopping_cart:", "catalog:view", "app_pages/commerce.py"),
    ],
    "AI & thử nghiệm": [
        MenuItem("AI Insight", "ai", ":material/psychology:", "ai:generate", "app_pages/ai.py"),
        MenuItem("Brief A/B", "brief", ":material/fact_check:", "ab_brief:generate", "app_pages/brief.py"),
    ],
    "Dữ liệu & tích hợp": [
        MenuItem("Tracking & SDK", "tracking", ":material/conversion_path:", "tracking:view", "app_pages/tracking.py"),
    ],
    "Quản trị": [
        MenuItem("Tài khoản", "users", ":material/manage_accounts:", "users:manage", "app_pages/users.py"),
        MenuItem("Vai trò & quyền", "roles", ":material/shield_person:", "roles:manage", "app_pages/roles.py"),
        MenuItem("Nhật ký hoạt động", "audit", ":material/receipt_long:", "audit:view", "app_pages/audit.py"),
        MenuItem("Cài đặt hệ thống", "settings", ":material/settings:", "settings:edit", "app_pages/settings.py"),
    ],
}
