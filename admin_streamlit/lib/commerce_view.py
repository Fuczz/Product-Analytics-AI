"""Tabs of the 'Cửa hàng' page (port of CommerceAdminPage.tsx).

Each resource uses the same pattern: pick a row in the table to edit it in the
form below, or leave nothing selected to create a new one. The backend still
enforces every permission; the UI only hides controls the role cannot use.
"""
from __future__ import annotations

import json
from typing import Any

import pandas as pd
import streamlit as st

from . import api, auth, ui
from .fmt import money

ORDER_STATUS = {"pending": "Chờ xác nhận", "confirmed": "Đã xác nhận", "shipped": "Đang giao",
                "completed": "Hoàn tất", "cancelled": "Đã hủy"}
PAYMENT_STATUS = {"pending": "Chưa thanh toán", "paid": "Đã thanh toán", "failed": "Thất bại",
                  "refunded": "Hoàn tiền"}
STATUS_COL = st.column_config.CheckboxColumn("Đang bật")


# --- helpers ------------------------------------------------------------------
def _img(url: str | None) -> str | None:
    """Relative /static/... paths are served by the API; make them absolute for the browser."""
    return f"{api.PUBLIC_API_URL}{url}" if url and url.startswith("/") else url


def _with_images(rows: list[dict], *fields: str) -> list[dict]:
    return [{**r, **{f"{f}_view": _img(r.get(f)) for f in fields}} for r in rows]


def _pick(rows: list[dict], key: str, columns: list[str], config: dict, *, height: int | str = "auto") -> dict | None:
    """Selectable table; returns the selected source row (or None)."""
    version = st.session_state.get(f"{key}__v", 0)
    df = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)
    event = st.dataframe(df, key=f"{key}__{version}", hide_index=True, on_select="rerun",
                         selection_mode="single-row", column_config=config, height=height,
                         alt=f"Bảng {key}")
    selected = event.selection.rows
    return rows[selected[0]] if selected and selected[0] < len(rows) else None


def _reset(key: str) -> None:
    st.session_state[f"{key}__v"] = st.session_state.get(f"{key}__v", 0) + 1


def _save(key: str, fn, message: str) -> None:
    _reset(key)
    ui.run_action(fn, message)


def _form_title(item: dict | None, label: str, name_field: str) -> None:
    if item:
        st.markdown(f"##### :material/edit: Sửa {label}: {item.get(name_field)}")
    else:
        st.markdown(f"##### :material/add_circle: Thêm {label}")
        st.caption("Chọn một dòng trong bảng phía trên để sửa.")


def _cancel(key: str, item: dict | None) -> None:
    if item and st.button("Hủy sửa", key=f"{key}__cancel", icon=":material/close:"):
        _reset(key)
        st.rerun()


def _int_or_none(value: Any) -> int | None:
    return None if value in (None, "", 0) else int(value)


def _search(rows: list[dict], key: str, fields: tuple[str, ...], placeholder: str) -> list[dict]:
    q = st.text_input("Tìm", key=f"{key}__q", placeholder=placeholder, icon=":material/search:",
                      label_visibility="collapsed").strip().lower()
    if not q:
        return rows
    return [r for r in rows if any(q in str(r.get(f) or "").lower() for f in fields)]


# --- products -------------------------------------------------------------------
@st.fragment(run_every=5)
def _embedding_card() -> None:
    try:
        s = api.embedding_status()
    except api.ApiError:
        st.caption("Không đọc được trạng thái embedding.")
        return
    st.markdown("##### :material/hub: Embedding tìm kiếm")
    st.metric("Vector đã tạo", f"{s['embedded_products']}/{s['active_products']}",
              delta=f"{s['pending_products']} chờ xử lý" if s["pending_products"] else "Đã đủ",
              delta_color="off" if s["pending_products"] else "normal", delta_arrow="off")
    if auth.can("catalog:manage") and st.button("Tạo lại embedding", disabled=not s["pending_products"],
                                                icon=":material/refresh:"):
        ui.run_action(api.rebuild_embeddings, "Đã gửi yêu cầu tạo lại embedding.", rerun=False)
        st.toast("Đã gửi yêu cầu tạo lại embedding.", icon=":material/check_circle:")


def products_tab() -> None:
    can_manage = auth.can("catalog:manage")
    products = auth.fetch(api.commerce, "products") or []
    categories = auth.fetch(api.commerce, "categories") or []
    brands = auth.fetch(api.commerce, "brands") or []
    media = auth.fetch(api.media_status) or {}

    left, right = st.columns(2)
    with left.container(border=True, height="stretch"):
        _embedding_card()
    with right.container(border=True, height="stretch"):
        st.markdown("##### :material/photo_library: Ảnh sản phẩm / Cloudinary")
        configured = media.get("cloudinary_configured")
        st.metric("Sản phẩm có ≥ 4 ảnh", f"{media.get('products_with_four_images', 0)}/{media.get('products', 0)}",
                  delta=f"{media.get('active_products_below_four', 0)} đang bán còn thiếu ảnh",
                  delta_color="off", delta_arrow="off")
        if not configured:
            st.caption(":orange[Chưa kết nối Cloudinary] — cấu hình 3 biến `CLOUDINARY_*` trong `.env` rồi khởi động lại API.")
        elif st.button("Kiểm tra Cloudinary", icon=":material/cloud_done:"):
            ui.run_action(api.test_media_connection,
                          "Cloudinary upload/delete ảnh thử thành công; catalog không thay đổi.")

    cat_label = {c["category_id"]: (f"{c['parent_name']} / " if c.get("parent_name") else "") + c["name"]
                 for c in categories}
    brand_label = {b["brand_id"]: b["name"] for b in brands}

    with st.container(border=True):
        st.markdown(f"##### :material/inventory_2: Catalog sản phẩm · {len(products)}")
        shown = _search(_with_images(products, "image_url"), "products", ("name", "slug", "brand"), "Tìm theo tên, slug, thương hiệu…")
        item = _pick(shown, "products",
                     ["image_url_view", "name", "slug", "brand", "price", "stock", "is_featured", "active"],
                     {"image_url_view": st.column_config.ImageColumn("Ảnh", width="small"),
                      "name": st.column_config.TextColumn("Sản phẩm", width="large"),
                      "slug": "Slug", "brand": "Thương hiệu",
                      "price": st.column_config.NumberColumn("Giá (₫)", format="localized"),
                      "stock": st.column_config.NumberColumn("Tồn", format="localized"),
                      "is_featured": st.column_config.CheckboxColumn("Nổi bật"),
                      "active": st.column_config.CheckboxColumn("Đang bán")},
                     height=380)

    if not can_manage:
        return
    with st.container(border=True):
        _form_title(item, "sản phẩm", "name")
        p = item or {}
        active_cats = [c["category_id"] for c in categories if c.get("active")]
        active_brands = [b["brand_id"] for b in brands if b.get("active")]
        with st.form(f"product_form_{p.get('product_id', 'new')}", border=False):
            c1, c2, c3 = st.columns(3)
            name = c1.text_input("Tên sản phẩm *", value=p.get("name", ""), max_chars=180)
            cat_options = [None, *active_cats]
            category_id = c2.selectbox("Danh mục", cat_options, format_func=lambda i: cat_label.get(i, "Chưa phân loại"),
                                       index=cat_options.index(p.get("category_id")) if p.get("category_id") in cat_options else 0)
            brand_options = [None, *active_brands]
            brand_id = c3.selectbox("Thương hiệu", brand_options, format_func=lambda i: brand_label.get(i, "Không có"),
                                    index=brand_options.index(p.get("brand_id")) if p.get("brand_id") in brand_options else 0)
            c1, c2, c3 = st.columns(3)
            price = c1.number_input("Giá bán (₫) *", min_value=0, step=1000, value=int(p.get("price") or 0))
            original_price = c2.number_input("Giá gốc (₫)", min_value=0, step=1000,
                                             value=int(p["original_price"]) if p.get("original_price") else None)
            stock = c3.number_input("Tồn kho *", min_value=0, step=1, value=int(p.get("stock") or 0))
            c1, c2 = st.columns(2)
            short_description = c1.text_input("Mô tả ngắn", value=p.get("short_description") or "", max_chars=500)
            image_url = c2.text_input("Ảnh chính (URL)", value=p.get("image_url") or "")
            images = st.text_area("Ảnh gallery (mỗi URL một dòng)", height=90,
                                  value="\n".join(i["url"] for i in p.get("images") or []),
                                  placeholder="Tải ảnh lên Cloudinary ở bên dưới hoặc nhập URL HTTPS")
            c1, c2 = st.columns(2)
            tags = c1.text_input("Tags (phân cách bằng dấu phẩy)", value=", ".join(p.get("tags") or []))
            sale_ends_at = c2.datetime_input("Kết thúc giảm giá", value=ui.parse_dt(p.get("sale_ends_at")),
                                             format="DD/MM/YYYY")
            c1, c2 = st.columns(2)
            specs = c1.text_area("Thông số (JSON)", height=130,
                                 value=json.dumps(p.get("specs") or {}, ensure_ascii=False, indent=2))
            description = c2.text_area("Mô tả chi tiết", height=130, value=p.get("description") or "", max_chars=10000)
            c1, c2, _ = st.columns([1, 1, 2])
            is_featured = c1.checkbox("Sản phẩm nổi bật", value=bool(p.get("is_featured")))
            active = c2.checkbox("Đang bán", value=bool(p.get("active")))
            submitted = st.form_submit_button("Lưu sản phẩm" if item else "Tạo sản phẩm", type="primary",
                                              icon=":material/save:")
        if submitted:
            try:
                spec_obj = json.loads(specs or "{}")
                assert isinstance(spec_obj, dict)
            except (ValueError, AssertionError):
                st.error("Thông số phải là JSON object hợp lệ.", icon=":material/error:")
            else:
                if len(name.strip()) < 2:
                    st.error("Tên sản phẩm cần ít nhất 2 ký tự.", icon=":material/error:")
                else:
                    body = {"name": name.strip(), "category_id": category_id, "brand_id": brand_id,
                            "price": price, "original_price": original_price or None, "stock": stock,
                            "description": description, "short_description": short_description,
                            "image_url": image_url or None,
                            "images": [x.strip() for x in images.splitlines() if x.strip()],
                            "specs": spec_obj, "tags": [t.strip() for t in tags.split(",") if t.strip()],
                            "sale_ends_at": ui.iso(sale_ends_at), "is_featured": is_featured, "active": active}
                    if item:
                        _save("products", lambda: api.commerce_update("products", item["product_id"], body),
                              "Đã cập nhật sản phẩm.")
                    else:
                        _save("products", lambda: api.commerce_create("products", body), "Đã tạo sản phẩm.")
        _cancel("products", item)

        if item:
            st.markdown("###### :material/cloud_upload: Tải ảnh lên Cloudinary")
            if not media.get("cloudinary_configured"):
                st.caption("Cần cấu hình Cloudinary để tải ảnh.")
            else:
                files = st.file_uploader("JPEG, PNG, WebP, AVIF · tối đa 8 MB/ảnh, 12 ảnh mỗi lần",
                                         type=["jpg", "jpeg", "png", "webp", "avif"], accept_multiple_files=True,
                                         max_upload_size=8, key=f"upload_{item['product_id']}")
                st.caption(f"Đang có {len(item.get('images') or [])} ảnh; nên có ít nhất 4.")
                if files and st.button(f"Tải {len(files)} ảnh lên", type="primary", disabled=len(files) > 12,
                                       icon=":material/upload:"):
                    with st.spinner("Đang tải ảnh…"):
                        ui.run_action(lambda: api.upload_product_images(item["product_id"], files),
                                      f"Đã tải {len(files)} ảnh lên Cloudinary.")
        else:
            st.caption(":material/info: Lưu sản phẩm trước, sau đó chọn sản phẩm để tải ảnh lên.")


# --- categories -----------------------------------------------------------------
def categories_tab() -> None:
    rows = auth.fetch(api.commerce, "categories") or []
    with st.container(border=True):
        st.markdown(f"##### :material/category: Danh mục cha và con · {len(rows)}")
        display = [{**r, "display_name": ("↳ " if r.get("parent_id") else "") + r["name"],
                    "relation": r.get("parent_name") or "Gốc"} for r in rows]
        item = _pick(display, "categories", ["display_name", "slug", "relation", "sort_order", "active"],
                     {"display_name": st.column_config.TextColumn("Danh mục", width="large"), "slug": "Slug",
                      "relation": "Danh mục cha", "sort_order": "Thứ tự", "active": STATUS_COL}, height=360)
    if not auth.can("catalog:manage"):
        return
    with st.container(border=True):
        _form_title(item, "danh mục", "name")
        c = item or {}
        roots = [r["category_id"] for r in rows if not r.get("parent_id") and r.get("active")
                 and r["category_id"] != c.get("category_id")]
        names = {r["category_id"]: r["name"] for r in rows}
        with st.form(f"category_form_{c.get('category_id', 'new')}", border=False):
            c1, c2, c3 = st.columns(3)
            name = c1.text_input("Tên danh mục *", value=c.get("name", ""))
            slug = c2.text_input("Slug", value=c.get("slug", ""), help="Để trống để tự tạo")
            parents = [None, *roots]
            parent_id = c3.selectbox("Danh mục cha", parents, format_func=lambda i: names.get(i, "Danh mục gốc"),
                                     index=parents.index(c.get("parent_id")) if c.get("parent_id") in parents else 0)
            c1, c2, c3 = st.columns(3)
            icon = c1.text_input("Icon hoặc ký hiệu", value=c.get("icon") or "")
            sort_order = c2.number_input("Thứ tự", min_value=0, step=1, value=int(c.get("sort_order") or 0))
            active = c3.checkbox("Đang hoạt động", value=c.get("active", True))
            submitted = st.form_submit_button("Lưu danh mục" if item else "Tạo danh mục", type="primary",
                                              icon=":material/save:")
        if submitted:
            body = {"name": name.strip(), "slug": slug.strip(), "parent_id": parent_id, "icon": icon,
                    "sort_order": sort_order, "active": active}
            if len(body["name"]) < 2:
                st.error("Tên danh mục cần ít nhất 2 ký tự.", icon=":material/error:")
            elif item:
                _save("categories", lambda: api.commerce_update("categories", item["category_id"], body),
                      "Đã cập nhật danh mục.")
            else:
                _save("categories", lambda: api.commerce_create("categories", body), "Đã tạo danh mục.")
        with st.container(horizontal=True):
            _cancel("categories", item)
            if item and item.get("active") and st.button("Ẩn danh mục", icon=":material/visibility_off:"):
                _save("categories", lambda: api.commerce_delete("categories", item["category_id"]), "Đã ẩn danh mục.")


# --- brands ------------------------------------------------------------------------
def brands_tab() -> None:
    rows = auth.fetch(api.commerce, "brands") or []
    with st.container(border=True):
        st.markdown(f"##### :material/sell: Thương hiệu · {len(rows)}")
        item = _pick(_with_images(rows, "logo_url"), "brands", ["logo_url_view", "name", "slug", "active"],
                     {"logo_url_view": st.column_config.ImageColumn("Logo", width="small"), "name": "Tên",
                      "slug": "Slug", "active": STATUS_COL}, height=340)
    if not auth.can("catalog:manage"):
        return
    with st.container(border=True):
        _form_title(item, "thương hiệu", "name")
        b = item or {}
        with st.form(f"brand_form_{b.get('brand_id', 'new')}", border=False):
            c1, c2, c3 = st.columns(3)
            name = c1.text_input("Tên *", value=b.get("name", ""))
            slug = c2.text_input("Slug", value=b.get("slug", ""))
            logo_url = c3.text_input("Logo URL", value=b.get("logo_url") or "")
            active = st.checkbox("Đang hoạt động", value=b.get("active", True))
            submitted = st.form_submit_button("Lưu thương hiệu" if item else "Tạo thương hiệu", type="primary",
                                              icon=":material/save:")
        if submitted:
            body = {"name": name.strip(), "slug": slug.strip(), "logo_url": logo_url or None, "active": active}
            if len(body["name"]) < 2:
                st.error("Tên thương hiệu cần ít nhất 2 ký tự.", icon=":material/error:")
            elif item:
                _save("brands", lambda: api.commerce_update("brands", item["brand_id"], body), "Đã cập nhật thương hiệu.")
            else:
                _save("brands", lambda: api.commerce_create("brands", body), "Đã tạo thương hiệu.")
        with st.container(horizontal=True):
            _cancel("brands", item)
            if item and item.get("active") and st.button("Ẩn thương hiệu", icon=":material/visibility_off:"):
                _save("brands", lambda: api.commerce_delete("brands", item["brand_id"]), "Đã ẩn thương hiệu.")


# --- banners -----------------------------------------------------------------------
BANNER_POSITIONS = {"home_hero": "Banner trang chủ", "promo_strip": "Dải ưu đãi"}


def banners_tab() -> None:
    rows = auth.fetch(api.commerce, "banners") or []
    with st.container(border=True):
        st.markdown(f"##### :material/view_carousel: Banner đã cấu hình · {len(rows)}")
        display = [{**r, "position_label": BANNER_POSITIONS.get(r["position"], r["position"])}
                   for r in _with_images(rows, "image_url")]
        item = _pick(display, "banners",
                     ["image_url_view", "title", "position_label", "sort_order", "starts_at", "ends_at", "active"],
                     {"image_url_view": st.column_config.ImageColumn("Ảnh", width="small"),
                      "title": st.column_config.TextColumn("Tiêu đề", width="large"), "position_label": "Vị trí",
                      "sort_order": "Thứ tự",
                      "starts_at": st.column_config.DatetimeColumn("Bắt đầu", format="DD/MM/YYYY HH:mm"),
                      "ends_at": st.column_config.DatetimeColumn("Kết thúc", format="DD/MM/YYYY HH:mm"),
                      "active": STATUS_COL})
    if not auth.can("promotions:manage"):
        return
    with st.container(border=True):
        _form_title(item, "banner", "title")
        b = item or {}
        with st.form(f"banner_form_{b.get('banner_id', 'new')}", border=False):
            c1, c2 = st.columns([2, 1])
            title = c1.text_input("Tiêu đề *", value=b.get("title", ""))
            positions = list(BANNER_POSITIONS)
            position = c2.selectbox("Vị trí", positions, format_func=BANNER_POSITIONS.get,
                                    index=positions.index(b["position"]) if b.get("position") in positions else 0)
            subtitle = st.text_area("Phụ đề", value=b.get("subtitle") or "", height=70)
            c1, c2, c3 = st.columns([2, 2, 1])
            image_url = c1.text_input("Ảnh URL", value=b.get("image_url") or "")
            link_url = c2.text_input("Đường dẫn", value=b.get("link_url") or "/shop")
            sort_order = c3.number_input("Thứ tự", min_value=0, step=1, value=int(b.get("sort_order") or 0))
            c1, c2, c3 = st.columns(3)
            starts_at = c1.datetime_input("Bắt đầu", value=ui.parse_dt(b.get("starts_at")), format="DD/MM/YYYY")
            ends_at = c2.datetime_input("Kết thúc", value=ui.parse_dt(b.get("ends_at")), format="DD/MM/YYYY")
            active = c3.checkbox("Đang hoạt động", value=b.get("active", True))
            submitted = st.form_submit_button("Lưu banner" if item else "Tạo banner", type="primary",
                                              icon=":material/save:")
        if submitted:
            body = {"title": title.strip(), "subtitle": subtitle, "image_url": image_url or None, "link_url": link_url,
                    "position": position, "sort_order": sort_order, "active": active,
                    "starts_at": ui.iso(starts_at), "ends_at": ui.iso(ends_at)}
            if len(body["title"]) < 2:
                st.error("Tiêu đề cần ít nhất 2 ký tự.", icon=":material/error:")
            elif item:
                _save("banners", lambda: api.commerce_update("banners", item["banner_id"], body), "Đã cập nhật banner.")
            else:
                _save("banners", lambda: api.commerce_create("banners", body), "Đã tạo banner.")
        with st.container(horizontal=True):
            _cancel("banners", item)
            if item:
                with st.popover("Xóa banner", icon=":material/delete:"):
                    st.markdown(f"Xóa vĩnh viễn banner **{item['title']}**?")
                    if st.button("Xác nhận xóa", type="primary", key="banner_delete"):
                        _save("banners", lambda: api.commerce_delete("banners", item["banner_id"]), "Đã xóa banner.")


# --- coupons -----------------------------------------------------------------------
def coupons_tab() -> None:
    rows = auth.fetch(api.commerce, "coupons") or []
    with st.container(border=True):
        st.markdown(f"##### :material/confirmation_number: Mã giảm giá · {len(rows)}")
        display = [{**r,
                    "offer": f"{r['discount_value']}%" if r["discount_type"] == "percent" else money(r["discount_value"]),
                    "condition": f"Từ {money(r.get('minimum_subtotal'))}",
                    "usage": f"{r.get('used_count', 0)} / {r['usage_limit'] if r.get('usage_limit') else '∞'}"}
                   for r in rows]
        item = _pick(display, "coupons", ["code", "offer", "condition", "usage", "ends_at", "active"],
                     {"code": "Mã", "offer": "Ưu đãi", "condition": "Điều kiện", "usage": "Lượt dùng",
                      "ends_at": st.column_config.DatetimeColumn("Hết hạn", format="DD/MM/YYYY"),
                      "active": STATUS_COL})
    if not auth.can("promotions:manage"):
        return
    with st.container(border=True):
        _form_title(item, "coupon", "code")
        c = item or {}
        with st.form(f"coupon_form_{c.get('coupon_id', 'new')}", border=False):
            c1, c2, c3 = st.columns(3)
            code = c1.text_input("Mã coupon *", value=c.get("code", ""), help="Chữ, số, - và _")
            types = {"percent": "Phần trăm", "fixed": "Số tiền cố định"}
            discount_type = c2.selectbox("Kiểu giảm", list(types), format_func=types.get,
                                         index=0 if c.get("discount_type", "percent") == "percent" else 1)
            discount_value = c3.number_input("Mức giảm (% hoặc ₫) *", min_value=0.0, step=1.0,
                                             value=float(c.get("discount_value") or 0))
            c1, c2, c3 = st.columns(3)
            minimum_subtotal = c1.number_input("Đơn tối thiểu (₫)", min_value=0, step=1000,
                                               value=int(c.get("minimum_subtotal") or 0))
            max_discount = c2.number_input("Giảm tối đa (₫)", min_value=0, step=1000,
                                           value=int(c["max_discount"]) if c.get("max_discount") else None)
            usage_limit = c3.number_input("Giới hạn lượt dùng", min_value=1, step=1, placeholder="Không giới hạn",
                                          value=int(c["usage_limit"]) if c.get("usage_limit") else None)
            c1, c2, c3 = st.columns(3)
            starts_at = c1.datetime_input("Bắt đầu", value=ui.parse_dt(c.get("starts_at")), format="DD/MM/YYYY")
            ends_at = c2.datetime_input("Kết thúc", value=ui.parse_dt(c.get("ends_at")), format="DD/MM/YYYY")
            active = c3.checkbox("Đang hoạt động", value=c.get("active", True))
            submitted = st.form_submit_button("Lưu coupon" if item else "Tạo coupon", type="primary",
                                              icon=":material/save:")
        if submitted:
            code = code.strip().upper()
            if len(code) < 3 or not code.replace("-", "").replace("_", "").isalnum():
                st.error("Mã coupon cần ≥ 3 ký tự, chỉ gồm chữ, số, - và _.", icon=":material/error:")
            elif discount_value <= 0 or (discount_type == "percent" and discount_value > 100):
                st.error("Mức giảm phải > 0 (và ≤ 100 nếu là phần trăm).", icon=":material/error:")
            else:
                body = {"code": code, "discount_type": discount_type, "discount_value": discount_value,
                        "minimum_subtotal": minimum_subtotal, "max_discount": max_discount or None,
                        "usage_limit": usage_limit, "starts_at": ui.iso(starts_at), "ends_at": ui.iso(ends_at),
                        "active": active}
                if item:
                    _save("coupons", lambda: api.commerce_update("coupons", item["coupon_id"], body),
                          "Đã cập nhật mã giảm giá.")
                else:
                    _save("coupons", lambda: api.commerce_create("coupons", body), "Đã tạo mã giảm giá.")
        with st.container(horizontal=True):
            _cancel("coupons", item)
            if item and item.get("active") and st.button("Ngừng coupon", icon=":material/block:"):
                _save("coupons", lambda: api.commerce_delete("coupons", item["coupon_id"]), "Đã ngừng coupon.")


# --- reviews -----------------------------------------------------------------------
def reviews_tab() -> None:
    rows = auth.fetch(api.commerce, "reviews") or []
    with st.container(border=True):
        st.markdown(f"##### :material/reviews: Kiểm duyệt đánh giá · {len(rows)}")
        display = [{**r, "stars": "★" * int(r["rating"]) + "☆" * (5 - int(r["rating"])),
                    "customer": r.get("customer_name") or "Khách mẫu",
                    "content": f"{r.get('title') or ''} — {r.get('body') or ''}"} for r in rows]
        item = _pick(display, "reviews", ["product_name", "customer", "stars", "content", "created_at", "active"],
                     {"product_name": "Sản phẩm", "customer": "Người mua", "stars": "Đánh giá",
                      "content": st.column_config.TextColumn("Nội dung", width="large"),
                      "created_at": st.column_config.DatetimeColumn("Ngày", format="DD/MM/YYYY"),
                      "active": st.column_config.CheckboxColumn("Công khai")}, height=420)
    if not item or not auth.can("reviews:manage"):
        st.caption("Chọn một đánh giá để ẩn/hiện hoặc xóa.")
        return
    with st.container(border=True):
        st.markdown(f"**{item['product_name']}** · {item['stars']} · {item['customer']}")
        st.markdown(f"**{item.get('title') or ''}**  \n{item.get('body') or ''}")
        with st.container(horizontal=True):
            if st.button("Ẩn đánh giá" if item["active"] else "Công khai", type="primary",
                         icon=":material/visibility_off:" if item["active"] else ":material/visibility:"):
                _save("reviews", lambda: api.commerce_update("reviews", item["review_id"],
                                                             {"active": not item["active"]}, method="PATCH"),
                      "Đã ẩn đánh giá." if item["active"] else "Đã công khai đánh giá.")
            with st.popover("Xóa vĩnh viễn", icon=":material/delete:"):
                st.markdown("Xóa vĩnh viễn đánh giá này? Không thể hoàn tác.")
                if st.button("Xác nhận xóa", type="primary", key="review_delete"):
                    _save("reviews", lambda: api.commerce_delete("reviews", item["review_id"]), "Đã xóa đánh giá.")


# --- orders ------------------------------------------------------------------------
def orders_tab() -> None:
    rows = auth.fetch(api.commerce, "orders") or []
    can_manage = auth.can("orders:manage")
    with st.container(border=True):
        st.markdown(f"##### :material/receipt_long: Đơn hàng gần đây · {len(rows)}")
        if can_manage:
            st.caption("Đổi trạng thái đơn / thanh toán trực tiếp trong bảng rồi bấm **Lưu thay đổi**.")
        df = pd.DataFrame(rows, columns=["order_id", "shipping_name", "email", "created_at", "total",
                                         "status", "payment_status"])
        df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce", utc=True)
        edited = st.data_editor(
            df, hide_index=True, key=f"orders_editor__{st.session_state.get('orders__v', 0)}", height=480,
            disabled=[c for c in df.columns if c not in ("status", "payment_status")] if can_manage else True,
            column_config={
                "order_id": st.column_config.TextColumn("Mã đơn", width="small"),
                "shipping_name": "Khách", "email": "Email",
                "created_at": st.column_config.DatetimeColumn("Ngày", format="DD/MM/YYYY HH:mm"),
                "total": st.column_config.NumberColumn("Tổng (₫)", format="localized"),
                "status": st.column_config.SelectboxColumn("Đơn hàng", options=list(ORDER_STATUS),
                                                           format_func=ORDER_STATUS.get, required=True),
                "payment_status": st.column_config.SelectboxColumn("Thanh toán", options=list(PAYMENT_STATUS),
                                                                   format_func=PAYMENT_STATUS.get, required=True),
            },
            alt="Danh sách đơn hàng",
        )
        if not can_manage:
            return
        changed = edited[(edited["status"] != df["status"]) | (edited["payment_status"] != df["payment_status"])]
        if st.button(f"Lưu thay đổi ({len(changed)})", type="primary", disabled=changed.empty,
                     icon=":material/save:"):
            def apply() -> None:
                for row in changed.itertuples():
                    api.commerce_update("orders", row.order_id,
                                        {"status": row.status, "payment_status": row.payment_status}, method="PATCH")
            _save("orders", apply, f"Đã cập nhật {len(changed)} đơn hàng.")


# --- customers ---------------------------------------------------------------------
def customers_tab() -> None:
    rows = auth.fetch(api.commerce, "customers") or []
    with st.container(border=True):
        st.markdown(f"##### :material/group: Khách hàng · {len(rows)}")
        shown = _search(rows, "customers", ("full_name", "email", "phone"), "Tìm theo tên, email, điện thoại…")
        st.dataframe(
            pd.DataFrame(shown, columns=["full_name", "email", "phone", "orders", "revenue"]), hide_index=True,
            height=480,
            column_config={"full_name": "Khách hàng", "email": "Email", "phone": "Điện thoại",
                           "orders": st.column_config.NumberColumn("Đơn", format="localized"),
                           "revenue": st.column_config.NumberColumn("Doanh thu (₫)", format="localized")},
            alt="Danh sách khách hàng",
        )


TABS = [
    ("products", "Sản phẩm", ":material/inventory_2:", "catalog:view", products_tab),
    ("categories", "Danh mục", ":material/category:", "catalog:view", categories_tab),
    ("brands", "Thương hiệu", ":material/sell:", "catalog:view", brands_tab),
    ("banners", "Banner", ":material/view_carousel:", "promotions:view", banners_tab),
    ("coupons", "Mã giảm giá", ":material/confirmation_number:", "promotions:view", coupons_tab),
    ("reviews", "Đánh giá", ":material/reviews:", "reviews:view", reviews_tab),
    ("orders", "Đơn hàng", ":material/receipt_long:", "orders:view", orders_tab),
    ("customers", "Khách hàng", ":material/group:", "customers:view", customers_tab),
]
