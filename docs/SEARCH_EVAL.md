# Search evaluation

Run `python -m scripts.eval_search` against the seeded local catalog.
Gold relevance is the exact seeded product for the first 10 cases and its seeded category for the remaining 20.
This is a small, coarse-label smoke benchmark rather than a user study.

| Mode | Recall@5 | MRR@5 |
|---|---:|---:|
| keyword | 0.547 | 0.636 |
| semantic | 0.662 | 0.873 |
| hybrid | 0.742 | 0.853 |

HTTP GET `/shop?q=…` p50/p95: 87.2/121.1 ms (30 real requests; CPU cores: 4, platform: Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.41).
Direct hybrid function p50/p95: 54.9/72.9 ms (warm query-vector cache).
Hybrid fallbacks: 3/30.

| Query | Expected label | Keyword top 1 | Semantic top 1 | Hybrid top 1 |
|---|---|---|---|---|
| tai nghe không dây | tai-nghe-khong-day | Tai nghe không dây | Tai nghe không dây | Tai nghe không dây |
| đồ nghe nhạc không dây | tai-nghe-khong-day | Tai nghe không dây | Tai nghe không dây | Tai nghe không dây |
| headphone bluetooth | tai-nghe-khong-day | Tai nghe không dây | Tai nghe không dây | Tai nghe không dây |
| tai nghe wireless | tai-nghe-khong-day | Tai nghe không dây | Tai nghe không dây | Phụ kiện di động: Logitech Flex Wireless Earphones |
| bình giữ nhiệt | binh-giu-nhiet | Bình giữ nhiệt | Bình giữ nhiệt | Bình giữ nhiệt |
| bình giữ lạnh đi học | binh-giu-nhiet | Bình giữ nhiệt | Bình giữ nhiệt | Bình giữ nhiệt |
| binh nuoc inox | binh-giu-nhiet | Bình giữ nhiệt | Bình giữ nhiệt | Bình giữ nhiệt |
| sổ kế hoạch tuần | so-ke-hoach-tuan | Sổ kế hoạch tuần | Sổ kế hoạch tuần | Sổ kế hoạch tuần |
| ghi chú lịch học | so-ke-hoach-tuan | Mỹ phẩm: Nivea Mascara Lash Princess | Mỹ phẩm: Nivea Mascara Lash Princess | Mỹ phẩm: Nivea Mascara Lash Princess |
| planner tuần | so-ke-hoach-tuan | Sổ kế hoạch tuần | Sổ kế hoạch tuần | Sổ kế hoạch tuần |
| áo sơ mi nam | mens-shirts | Giày nam: Casio Air Jordan 1 Red And Black | Áo nam: Nike Man Short Sleeve Shirt | Áo nam: Nike Man Short Sleeve Shirt |
| áo sơ mi kẻ caro cho nam | mens-shirts | Giày nam: Casio Air Jordan 1 Red And Black | Áo nam: Nike Man Short Sleeve Shirt | Áo nam: Puma Men Check Shirt |
| váy mùa hè | tops | Nội thất: Mộc Select Saarinen Executive Conference Chair | Áo & trang phục: Casio Girl Summer Dress | Áo & trang phục: Casio Girl Summer Dress |
| đầm dự tiệc nữ | womens-dresses | Túi nữ: Casio Women Bag | Đầm nữ: Mộc Select Corset With Black Skirt | Đầm nữ: Mộc Select Corset With Black Skirt |
| giày chạy bộ nam | mens-shoes | Giày nam: Casio Air Jordan 1 Red And Black | Giày nam: Nike Sports Sneakers Off White & Red | Giày nam: Nike Sports Sneakers Off White & Red |
| giày thể thao nữ | womens-shoes | Túi nữ: Puma Women's Leather Bag | Giày nữ: Nike Shoes | Giày nữ: Puma Red Shoes |
| đồng hồ đeo tay nam | mens-watches | Giày nam: Casio Air Jordan 1 Red And Black | Đồng hồ nam: Casio Brown Leather Belt Watch | Đồng hồ nam: Mộc Select Master Collection |
| đồng hồ nữ màu vàng | womens-watches | Túi nữ: Casio Women Bag | Đồng hồ nữ: Casio Ingenieur Automatic Steel | Đồng hồ nữ: Mộc Select Cellini Moonphase |
| kính râm chống nắng | sunglasses | Kính mát: Puma Party Glasses | Kính mát: Mộc Select Classic Sun Glasses | Kính mát: Mộc Select Classic Sun Glasses |
| điện thoại android | smartphones | Điện thoại: Xiaomi iPhone 13 Pro | Điện thoại: Samsung Galaxy S10 | Điện thoại: Samsung Galaxy S10 |
| máy tính xách tay | laptops | Máy tính bảng: Xiaomi iPad Mini 2021 Starlight | Laptop: Apple Matebook X Pro | Máy tính bảng: Sony Galaxy Tab S8 Plus Grey |
| máy tính bảng học online | tablets | Máy tính bảng: Xiaomi iPad Mini 2021 Starlight | Máy tính bảng: Logitech Galaxy Tab White | Máy tính bảng: Logitech Galaxy Tab White |
| ốp lưng điện thoại | mobile-accessories | Túi nữ: Casio Women Bag | Phụ kiện di động: Logitech Flex Wireless Earphones | Điện thoại: Samsung K1 |
| phụ kiện công nghệ | phu-kien-cong-nghe | Phụ kiện di động: Apple iPhone Charger | Phụ kiện di động: Logitech AirPods Max Silver | Phụ kiện di động: Sony TV Studio Camera Pedestal |
| nồi chảo nhà bếp | kitchen-accessories | Đồ dùng nhà bếp: Philips Knife | Đồ dùng nhà bếp: Philips Knife | Đồ dùng nhà bếp: Philips Black Aluminium Cup |
| đồ trang trí phòng khách | home-decoration | Túi nữ: Casio Women Bag | Nội thất: IKEA Sofa | Trang trí nhà: Philips Decoration Swing |
| nội thất gia đình | furniture | Nội thất: Mộc Select Saarinen Executive Conference Chair | Trang trí nhà: Mộc Select Family Tree Photo Frame | Nội thất: Mộc Select Bed |
| nước hoa nữ | fragrances | Nước hoa: Nivea Coco Noir Eau De | Nước hoa: L'Oréal Dolce Shine Eau de | Nước hoa: L'Oréal Dolce Shine Eau de |
| kem dưỡng da | skin-care | Nội thất: Mộc Select Saarinen Executive Conference Chair | Thực phẩm & nhu yếu phẩm: Philips Ice Cream | Mỹ phẩm: L'Oréal Powder Canister |
| balo túi xách nữ | womens-bags | Túi nữ: Casio Women Bag | Túi nữ: Casio Women Bag | Túi nữ: Mộc Select White Faux Leather Backpack |
