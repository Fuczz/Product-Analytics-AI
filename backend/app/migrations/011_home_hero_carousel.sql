DELETE FROM commerce.banners
WHERE position='home_hero'
  AND title IN ('Khám phá công nghệ mới','Làm mới không gian sống','Chăm chút phong cách mỗi ngày');

INSERT INTO commerce.banners(title,subtitle,image_url,link_url,position,sort_order,active,starts_at,ends_at)
SELECT campaign.title,campaign.subtitle,p.image_url,campaign.link_url,'home_hero',campaign.sort_order,TRUE,NULL,NULL
FROM (VALUES
  ('Âm thanh theo cách riêng của bạn','Tai nghe không dây gọn nhẹ, sẵn sàng đồng hành cùng bạn mỗi ngày.','tai-nghe-khong-day','/shop/products/tai-nghe-khong-day',1),
  ('Giữ trọn nhiệt độ, theo bạn cả ngày','Bình giữ nhiệt tiện dụng cho bàn làm việc, lớp học và những chuyến đi.','binh-giu-nhiet','/shop/products/binh-giu-nhiet',2),
  ('Lên kế hoạch cho tuần mới','Một cuốn sổ nhỏ giúp bạn gom lại ý tưởng và việc cần làm.','so-ke-hoach-tuan','/shop/products/so-ke-hoach-tuan',3),
  ('Thắp sáng góc nhà yêu thích','Khám phá chiếc đèn bàn tinh giản cho không gian thêm ấm áp.','demo-table-lamp-47','/shop/products/demo-table-lamp-47',4)
) AS campaign(title,subtitle,product_slug,link_url,sort_order)
JOIN commerce.products p ON p.slug=campaign.product_slug
ON CONFLICT(position,title) DO UPDATE SET
  subtitle=EXCLUDED.subtitle,image_url=EXCLUDED.image_url,link_url=EXCLUDED.link_url,
  sort_order=EXCLUDED.sort_order,active=TRUE,starts_at=NULL,ends_at=NULL;
