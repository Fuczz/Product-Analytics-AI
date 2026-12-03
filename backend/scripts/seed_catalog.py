"""Seed a Vietnamese demo catalog from an offline DummyJSON snapshot.

Run with ``python -m scripts.seed_catalog`` (offline snapshot) or pass
``--refresh`` to fetch and refresh the committed snapshot first.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import unicodedata
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from uuid import uuid5, NAMESPACE_URL

import httpx
from sqlalchemy import text

from app.db import engine

BACKEND = Path(__file__).resolve().parents[1]
SNAPSHOT = BACKEND / "seed_data" / "catalog.json"
STATIC_PRODUCTS = BACKEND / "app" / "static" / "products"
SOURCE_URL = "https://dummyjson.com/products?limit=0"
RATE_DEFAULT = Decimal("25000")
STARTER_IMAGES = {"tai-nghe-khong-day": "/static/headphones.svg",
                  "binh-giu-nhiet": "/static/bottle.svg",
                  "so-ke-hoach-tuan": "/static/planner.svg"}

# (parent slug, Vietnamese parent label, icon, child label, short description)
CATEGORY_MAP: dict[str, tuple[str, str, str, str, str]] = {
    "beauty": ("lam-dep", "Làm đẹp & chăm sóc cá nhân", "✿", "Mỹ phẩm", "Mỹ phẩm và sản phẩm chăm sóc cá nhân."),
    "fragrances": ("lam-dep", "Làm đẹp & chăm sóc cá nhân", "✿", "Nước hoa", "Hương thơm và nước hoa dùng hằng ngày."),
    "skin-care": ("lam-dep", "Làm đẹp & chăm sóc cá nhân", "✿", "Chăm sóc da", "Sản phẩm chăm sóc và dưỡng da."),
    "furniture": ("nha-cua", "Nhà cửa & nội thất", "⌂", "Nội thất", "Nội thất tiện dụng cho không gian sống."),
    "home-decoration": ("nha-cua", "Nhà cửa & nội thất", "⌂", "Trang trí nhà", "Đồ trang trí tạo điểm nhấn cho căn nhà."),
    "kitchen-accessories": ("nha-cua", "Nhà cửa & nội thất", "⌂", "Đồ dùng nhà bếp", "Dụng cụ thiết yếu cho gian bếp."),
    "groceries": ("doi-song", "Đời sống hằng ngày", "◉", "Thực phẩm & nhu yếu phẩm", "Mặt hàng tiêu dùng và nhu yếu phẩm."),
    "laptops": ("cong-nghe", "Công nghệ & điện tử", "⌘", "Laptop", "Máy tính xách tay cho công việc và giải trí."),
    "smartphones": ("cong-nghe", "Công nghệ & điện tử", "⌘", "Điện thoại", "Điện thoại thông minh và thiết bị di động."),
    "mobile-accessories": ("cong-nghe", "Công nghệ & điện tử", "⌘", "Phụ kiện di động", "Phụ kiện bảo vệ và mở rộng thiết bị di động."),
    "tablets": ("cong-nghe", "Công nghệ & điện tử", "⌘", "Máy tính bảng", "Máy tính bảng cho học tập và giải trí."),
    "mens-shirts": ("thoi-trang-nam", "Thời trang nam", "◇", "Áo nam", "Trang phục nam dễ phối trong nhiều dịp."),
    "mens-shoes": ("thoi-trang-nam", "Thời trang nam", "◇", "Giày nam", "Giày dép nam cho công việc và sinh hoạt."),
    "mens-watches": ("thoi-trang-nam", "Thời trang nam", "◇", "Đồng hồ nam", "Đồng hồ và phụ kiện thời trang nam."),
    "tops": ("thoi-trang-nam", "Thời trang nam", "◇", "Áo & trang phục", "Trang phục cơ bản cho phong cách hằng ngày."),
    "womens-bags": ("thoi-trang-nu", "Thời trang nữ", "◇", "Túi nữ", "Túi xách thiết kế cho nhu cầu hằng ngày."),
    "womens-dresses": ("thoi-trang-nu", "Thời trang nữ", "◇", "Đầm nữ", "Trang phục nữ cho nhiều phong cách."),
    "womens-jewellery": ("thoi-trang-nu", "Thời trang nữ", "◇", "Trang sức nữ", "Trang sức tạo điểm nhấn cho trang phục."),
    "womens-shoes": ("thoi-trang-nu", "Thời trang nữ", "◇", "Giày nữ", "Giày dép nữ tiện dụng và thời trang."),
    "womens-watches": ("thoi-trang-nu", "Thời trang nữ", "◇", "Đồng hồ nữ", "Đồng hồ và phụ kiện thời trang nữ."),
    "sunglasses": ("thoi-trang-nu", "Thời trang nữ", "◇", "Kính mát", "Kính mát và phụ kiện thời trang."),
    "sports-accessories": ("the-thao", "Thể thao & ngoài trời", "↗", "Phụ kiện thể thao", "Phụ kiện hỗ trợ vận động và luyện tập."),
    "motorcycle": ("xe-co", "Xe cộ & phụ kiện", "↗", "Xe máy", "Sản phẩm mô phỏng thuộc nhóm xe máy."),
    "vehicle": ("xe-co", "Xe cộ & phụ kiện", "↗", "Xe cộ", "Sản phẩm mô phỏng thuộc nhóm phương tiện."),
}

BRAND_FALLBACKS = [
    "Anker", "Samsung", "Apple", "Xiaomi", "Sony", "Logitech", "L'Oréal", "Nivea",
    "IKEA", "Philips", "Adidas", "Nike", "Puma", "Casio", "Mộc Select",
]
BRANDS_BY_PARENT = {
    "cong-nghe": ["Anker", "Samsung", "Apple", "Xiaomi", "Sony", "Logitech"],
    "lam-dep": ["L'Oréal", "Nivea", "Mộc Select"],
    "nha-cua": ["IKEA", "Philips", "Mộc Select"],
    "doi-song": ["Philips", "Mộc Select"],
    "thoi-trang-nam": ["Adidas", "Nike", "Puma", "Casio", "Mộc Select"],
    "thoi-trang-nu": ["Nike", "Puma", "Casio", "Mộc Select"],
    "the-thao": ["Adidas", "Nike", "Puma"],
    "xe-co": ["Mộc Select", "Anker"],
}
DESC_BY_PARENT = {
    "lam-dep": "Công thức và thiết kế hướng đến trải nghiệm chăm sóc cá nhân tiện lợi.",
    "nha-cua": "Giải pháp gọn gàng, hữu ích để hoàn thiện không gian sống.",
    "doi-song": "Lựa chọn thiết thực cho những nhu cầu thường ngày của gia đình.",
    "cong-nghe": "Thiết bị và phụ kiện hỗ trợ làm việc, học tập và giải trí.",
    "thoi-trang-nam": "Kiểu dáng linh hoạt, dễ kết hợp trong phong cách thường ngày.",
    "thoi-trang-nu": "Thiết kế tinh tế, phù hợp nhiều phong cách và dịp sử dụng.",
    "the-thao": "Phụ kiện hữu ích cho vận động, luyện tập và hoạt động ngoài trời.",
    "xe-co": "Sản phẩm mô phỏng để minh họa danh mục phụ kiện phương tiện.",
}
REVIEW_TITLES = ["Đúng như mong đợi", "Thiết kế đẹp", "Dùng khá tiện", "Đóng gói cẩn thận", "Sẽ cân nhắc mua lại"]
REVIEW_BODIES = [
    "Sản phẩm phù hợp nhu cầu sử dụng hằng ngày, thông tin mô tả dễ hiểu.",
    "Mẫu mã gọn đẹp, trải nghiệm sử dụng ổn trong tầm giá.",
    "Giao diện demo có dữ liệu đánh giá minh họa để thử phần hiển thị.",
    "Chất lượng hoàn thiện tốt, đóng gói gọn gàng và chỉn chu.",
]
PALETTES = {
    "lam-dep": ("#F7E7EA", "#BA7081", "#78414D", "✿"),
    "nha-cua": ("#F1E9D9", "#B79563", "#6E5638", "⌂"),
    "doi-song": ("#E8EFE3", "#82A477", "#466643", "◉"),
    "cong-nghe": ("#E4EAF0", "#7793AE", "#405B76", "⌘"),
    "thoi-trang-nam": ("#E9E7E3", "#8B8985", "#4A4946", "◇"),
    "thoi-trang-nu": ("#F2E7ED", "#B58A9E", "#704C5D", "◇"),
    "the-thao": ("#E6EFEA", "#71A18E", "#3D6B59", "↗"),
    "xe-co": ("#E8EBEE", "#7D8995", "#4D5861", "↗"),
}


class CatalogSource(ABC):
    """Abstraction over remote and offline catalog sources."""

    @abstractmethod
    def load(self) -> dict[str, Any]: ...


class SnapshotSource(CatalogSource):
    def load(self) -> dict[str, Any]:
        if not SNAPSHOT.exists():
            raise FileNotFoundError(f"Thiếu snapshot offline: {SNAPSHOT}")
        return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


class DummyJsonSource(CatalogSource):
    def load(self) -> dict[str, Any]:
        response = httpx.get(SOURCE_URL, timeout=30, follow_redirects=True)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data.get("products"), list) or len(data["products"]) < 120:
            raise ValueError("Nguồn dữ liệu trả về dưới 120 sản phẩm")
        return data


def slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def save_snapshot(data: dict[str, Any]) -> None:
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    # Keep only fields used by the demo; omit third-party image URLs and reviewer identifiers.
    fields = ("id", "title", "description", "category", "price", "discountPercentage", "rating", "stock",
              "brand", "tags", "dimensions", "weight", "warrantyInformation")
    snapshot = {"source":SOURCE_URL, "fetched_at":datetime.now(timezone.utc).isoformat(),
                "total":data.get("total",len(data.get("products",[]))),
                "products":[{key:product[key] for key in fields if key in product} for product in data.get("products",[])]}
    SNAPSHOT.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def localized_name(raw: dict[str, Any], category_label: str, brand: str) -> str:
    # Keep the fictional model recognizable and label its product type in Vietnamese.
    title = str(raw.get("title") or "Sản phẩm mẫu").strip()
    source_brand = str(raw.get("brand") or "").strip()
    if source_brand and title.lower().startswith(source_brand.lower()):
        title = title[len(source_brand):].strip(" -")
    return f"{category_label}: {brand} {title}".strip()


def vnd_price(value: Any, rate: Decimal) -> int:
    converted = Decimal(str(value)) * rate
    return int((converted / Decimal(1000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * 1000)


def make_svg(parent_slug: str, title: str) -> str:
    bg, accent, dark, symbol = PALETTES[parent_slug]
    safe = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="900" height="700" viewBox="0 0 900 700" role="img" aria-label="Minh họa danh mục {safe}">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop stop-color="{bg}"/><stop offset="1" stop-color="#fff"/></linearGradient></defs>
<rect width="900" height="700" rx="32" fill="url(#g)"/><circle cx="725" cy="122" r="190" fill="{accent}" opacity=".20"/><circle cx="150" cy="620" r="210" fill="{accent}" opacity=".13"/>
<rect x="285" y="150" width="330" height="330" rx="84" fill="{accent}" opacity=".92"/><rect x="312" y="177" width="276" height="276" rx="68" fill="none" stroke="#fff" stroke-opacity=".55" stroke-width="4"/>
<text x="450" y="372" text-anchor="middle" dominant-baseline="middle" font-family="Arial,sans-serif" font-size="150" font-weight="700" fill="#fff">{symbol}</text>
<text x="450" y="558" text-anchor="middle" font-family="Arial,sans-serif" font-size="28" font-weight="700" fill="{dark}">{safe}</text></svg>'''


def seed(data: dict[str, Any], rate: Decimal) -> dict[str, int]:
    products = data.get("products", [])
    if len(products) < 120:
        raise ValueError(f"Cần ít nhất 120 sản phẩm, snapshot chỉ có {len(products)}")
    STATIC_PRODUCTS.mkdir(parents=True, exist_ok=True)
    # Produce original local illustrations; the third-party image URLs are intentionally not used.
    for parent_slug, parent_name in dict.fromkeys((v[0], v[1]) for v in CATEGORY_MAP.values()).keys():
        (STATIC_PRODUCTS / f"{parent_slug}.svg").write_text(make_svg(parent_slug, parent_name), encoding="utf-8")

    counts = {"categories": 0, "brands": 0, "products": 0, "images": 0, "reviews": 0, "banners": 0}
    brand_names = set(BRAND_FALLBACKS)
    now = datetime.now(timezone.utc)

    with engine.begin() as conn:
        parents: dict[str, int] = {}
        unique_parents = dict.fromkeys((v[0], v[1], v[2]) for v in CATEGORY_MAP.values())
        for order, (slug, name, icon) in enumerate(unique_parents, start=1):
            conn.execute(text("""INSERT INTO commerce.categories(name,slug,description,parent_id,icon,sort_order)
              VALUES (:name,:slug,:description,NULL,:icon,:sort) ON CONFLICT(slug) DO UPDATE SET
              name=EXCLUDED.name,description=EXCLUDED.description,icon=EXCLUDED.icon,sort_order=EXCLUDED.sort_order"""),
              {"name":name,"slug":slug,"description":f"Sản phẩm thuộc nhóm {name.lower()} được chọn lọc.","icon":icon,"sort":order})
            parents[slug] = int(conn.execute(text("SELECT category_id FROM commerce.categories WHERE slug=:slug"),{"slug":slug}).scalar_one())
        counts["categories"] += len(parents)

        child_ids: dict[str, int] = {}
        for order, (source_slug, values) in enumerate(CATEGORY_MAP.items(), start=1):
            parent_slug, _parent_name, icon, child_name, description = values
            slug = slugify(source_slug)
            conn.execute(text("""INSERT INTO commerce.categories(name,slug,description,parent_id,icon,sort_order)
              VALUES (:name,:slug,:description,:parent,:icon,:sort) ON CONFLICT(slug) DO UPDATE SET
              name=EXCLUDED.name,description=EXCLUDED.description,parent_id=EXCLUDED.parent_id,
              icon=EXCLUDED.icon,sort_order=EXCLUDED.sort_order"""),
              {"name":child_name,"slug":slug,"description":description,"parent":parents[parent_slug],"icon":icon,"sort":order})
            child_ids[source_slug] = int(conn.execute(text("SELECT category_id FROM commerce.categories WHERE slug=:slug"),{"slug":slug}).scalar_one())
        counts["categories"] += len(child_ids)

        for brand in sorted(brand_names):
            slug = slugify(brand)
            conn.execute(text("INSERT INTO commerce.brands(name,slug,logo_url) VALUES (:name,:slug,NULL) ON CONFLICT(slug) DO UPDATE SET name=EXCLUDED.name"),
                         {"name":brand,"slug":slug})
        counts["brands"] = len(brand_names)
        brand_ids = {name: int(conn.execute(text("SELECT brand_id FROM commerce.brands WHERE slug=:slug"), {"slug":slugify(name)}).scalar_one()) for name in brand_names}

        review_index = 0
        for raw in products:
            source_id = int(raw["id"])
            category_slug = str(raw.get("category") or "").strip()
            if category_slug not in CATEGORY_MAP:
                raise ValueError(f"Chưa có ánh xạ tiếng Việt cho danh mục: {category_slug}")
            parent_slug, parent_name, _icon, child_name, _desc = CATEGORY_MAP[category_slug]
            source_brand = str(raw.get("brand") or "").strip()
            parent_brands = BRANDS_BY_PARENT[parent_slug]
            brand = parent_brands[source_id % len(parent_brands)]
            brand_id = brand_ids[brand]
            name = localized_name(raw, child_name, brand)
            product_slug = f"demo-{slugify(raw.get('title') or 'san-pham')}-{source_id}"
            sale_price = vnd_price(raw.get("price", 0), rate)
            discount_pct = min(max(Decimal(str(raw.get("discountPercentage") or 0)) / 100, Decimal("0.05")), Decimal("0.35"))
            original_price = vnd_price(Decimal(sale_price) / Decimal(1000) / (Decimal(1) - discount_pct), Decimal(1000))
            dimensions = raw.get("dimensions") or {}
            specs = {
                "loai": child_name,
                "khoi_luong_kg": raw.get("weight"),
                "kich_thuoc_cm": {k: dimensions[k] for k in ("width", "height", "depth") if k in dimensions},
                "bao_hanh_mau": raw.get("warrantyInformation"),
                "nguon_ma": "DummyJSON",
            }
            parent_desc = DESC_BY_PARENT[parent_slug]
            short = f"{child_name} {brand}, lựa chọn tiện dụng cho nhu cầu hằng ngày."
            description = f"{name} thuộc danh mục {child_name.lower()}. {parent_desc} Đây là dữ liệu sản phẩm hư cấu phục vụ trình diễn cửa hàng và phân tích."
            tags = list(dict.fromkeys([child_name.lower(), parent_name.lower(), brand.lower(), "mẫu demo"]))
            sold = 35 + ((source_id * 137) % 4200)
            rating = Decimal(str(raw.get("rating") or 0)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            rating = min(max(rating, Decimal("0.0")), Decimal("5.0"))
            rating_count = 18 + ((source_id * 29) % 460)
            featured = source_id % 7 == 0
            image_url = f"/static/products/{parent_slug}.svg"
            conn.execute(text("""INSERT INTO commerce.products(product_id,category_id,name,slug,description,price,stock,image_url,active,
              brand_id,original_price,short_description,specs,tags,sold_count,rating_avg,rating_count,is_featured,sale_ends_at)
              VALUES (:id,:category,:name,:slug,:description,:price,:stock,:image,TRUE,:brand,:original,:short,
              CAST(:specs AS jsonb),:tags,:sold,:rating,:rating_count,:featured,:sale_ends)
              ON CONFLICT(slug) DO UPDATE SET category_id=EXCLUDED.category_id,name=EXCLUDED.name,description=EXCLUDED.description,
              price=EXCLUDED.price,stock=EXCLUDED.stock,
              image_url=CASE WHEN EXISTS (SELECT 1 FROM commerce.product_images pi
                WHERE pi.product_id=products.product_id AND pi.storage_provider='cloudinary')
                THEN products.image_url ELSE EXCLUDED.image_url END,brand_id=EXCLUDED.brand_id,
              original_price=EXCLUDED.original_price,short_description=EXCLUDED.short_description,specs=EXCLUDED.specs,
              tags=EXCLUDED.tags,sold_count=EXCLUDED.sold_count,rating_avg=EXCLUDED.rating_avg,rating_count=EXCLUDED.rating_count,
              is_featured=EXCLUDED.is_featured,sale_ends_at=EXCLUDED.sale_ends_at,updated_at=now()"""),
              {"id":str(uuid5(NAMESPACE_URL,f"dummyjson-product:{source_id}")),"category":child_ids[category_slug],"name":name,
               "slug":product_slug,"description":description,"price":sale_price,"stock":max(0,int(raw.get("stock") or 0)),
               "image":image_url,"brand":brand_id,"original":original_price,"short":short,
               "specs":json.dumps(specs,ensure_ascii=False),"tags":tags,"sold":sold,"rating":rating,"rating_count":rating_count,
               "featured":featured,"sale_ends":now+timedelta(days=7) if discount_pct>0 else None})
            product_id = str(uuid5(NAMESPACE_URL,f"dummyjson-product:{source_id}"))
            counts["products"] += 1
            has_cloud_gallery=conn.execute(text("SELECT 1 FROM commerce.product_images WHERE product_id=:product AND storage_provider='cloudinary' LIMIT 1"),
                                           {"product":product_id}).first()
            if not has_cloud_gallery:
                conn.execute(text("""INSERT INTO commerce.product_images(product_id,url,alt,sort_order)
                  VALUES (:product,:url,:alt,0) ON CONFLICT(product_id,url) DO UPDATE SET alt=EXCLUDED.alt"""),
                  {"product":product_id,"url":image_url,"alt":f"Minh họa {child_name.lower()} - {name}"})
            counts["images"] += 1

            source_reviews = raw.get("reviews") or []
            review_samples = source_reviews[:3] if source_reviews else [{"rating":4},{"rating":5}]
            for item_no, source_review in enumerate(review_samples, start=1):
                review_index += 1
                review_rating = min(5,max(1,int(round(float(source_review.get("rating") or 4)))))
                conn.execute(text("""INSERT INTO commerce.reviews(product_id,customer_id,rating,title,body,created_at,seed_key)
                  VALUES (:product,NULL,:rating,:title,:body,:created,:key)
                  ON CONFLICT(seed_key) DO UPDATE SET rating=EXCLUDED.rating,title=EXCLUDED.title,body=EXCLUDED.body"""),
                  {"product":product_id,"rating":review_rating,"title":REVIEW_TITLES[(source_id+item_no)%len(REVIEW_TITLES)],
                   "body":REVIEW_BODIES[(source_id+item_no)%len(REVIEW_BODIES)],
                   "created":now-timedelta(days=(source_id*3+item_no)%360),"key":f"dummyjson:{source_id}:{item_no}"})
                counts["reviews"] += 1

        banners = [
            ("Âm thanh theo cách riêng của bạn", "Tai nghe không dây gọn nhẹ, sẵn sàng đồng hành cùng bạn mỗi ngày.", "tai-nghe-khong-day", "/shop/products/tai-nghe-khong-day"),
            ("Giữ trọn nhiệt độ, theo bạn cả ngày", "Bình giữ nhiệt tiện dụng cho bàn làm việc, lớp học và những chuyến đi.", "binh-giu-nhiet", "/shop/products/binh-giu-nhiet"),
            ("Lên kế hoạch cho tuần mới", "Một cuốn sổ nhỏ giúp bạn gom lại ý tưởng và việc cần làm.", "so-ke-hoach-tuan", "/shop/products/so-ke-hoach-tuan"),
            ("Thắp sáng góc nhà yêu thích", "Khám phá chiếc đèn bàn tinh giản cho không gian thêm ấm áp.", "demo-table-lamp-47", "/shop/products/demo-table-lamp-47"),
        ]
        for order, (title, subtitle, product_slug, link_url) in enumerate(banners, start=1):
            image_url = conn.execute(text("SELECT image_url FROM commerce.products WHERE slug=:slug"),
                                     {"slug":product_slug}).scalar_one_or_none()
            # Starter products from migration 001 have no image_url on a fresh DB until
            # galleries are imported; use the same SVGs the storefront template shows.
            image_url = image_url or STARTER_IMAGES.get(product_slug)
            if not image_url:
                raise RuntimeError(f"Không tìm thấy ảnh banner cho sản phẩm {product_slug}")
            conn.execute(text("""INSERT INTO commerce.banners(title,subtitle,image_url,link_url,position,sort_order,active,starts_at,ends_at)
              VALUES (:title,:subtitle,:image,:link,'home_hero',:sort,TRUE,NULL,NULL)
              ON CONFLICT(position,title) DO UPDATE SET subtitle=EXCLUDED.subtitle,image_url=EXCLUDED.image_url,
              link_url=EXCLUDED.link_url,sort_order=EXCLUDED.sort_order,active=TRUE"""),
              {"title":title,"subtitle":subtitle,"image":image_url,"link":link_url,"sort":order})
        counts["banners"] = len(banners)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed 120+ demo products into commerce catalog")
    parser.add_argument("--refresh", action="store_true", help="Fetch latest DummyJSON and update offline snapshot before seeding")
    parser.add_argument("--offline", action="store_true", help="Never access the network; use committed snapshot")
    parser.add_argument("--rate", type=Decimal, default=Decimal(os.getenv("CATALOG_USD_TO_VND", str(RATE_DEFAULT))),
                        help="Fixed USD→VND conversion rate for reproducible demo prices")
    args = parser.parse_args()
    if args.rate <= 0:
        parser.error("--rate phải lớn hơn 0")
    if args.offline and args.refresh:
        parser.error("Không thể dùng --offline và --refresh cùng lúc")

    if args.refresh:
        data = DummyJsonSource().load()
        save_snapshot(data)
        source = "DummyJSON (fresh snapshot)"
    else:
        data = SnapshotSource().load()
        source = "offline snapshot"
    counts = seed(data, args.rate)
    print(f"Nguồn: {source}; tỷ giá cố định: 1 USD = {args.rate:,.0f} VND")
    print(f"Seed idempotent hoàn tất: {json.dumps(counts,ensure_ascii=False,sort_keys=True)}")


if __name__ == "__main__":
    main()
