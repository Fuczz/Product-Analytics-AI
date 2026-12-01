"""Backfill gallery resolution quality metadata without changing stored images or embeddings."""
from __future__ import annotations

import tempfile
from pathlib import Path

import httpx
from sqlalchemy import text

from app.db import engine
from app.multimodal import _download_image, _image_quality


def main() -> None:
    with engine.connect() as conn:
        rows=conn.execute(text("""SELECT image_id,url FROM commerce.product_images
          WHERE url NOT LIKE '/static/%' AND image_quality_score IS NULL ORDER BY image_id""")).all()
    pending=len(rows);updated=skipped=0
    timeout=httpx.Timeout(20.0,connect=8.0)
    with httpx.Client(timeout=timeout,follow_redirects=False,headers={"User-Agent":"MocMarket-image-quality/1.0"}) as client:
        with tempfile.TemporaryDirectory(prefix="moc-image-quality-") as folder:
            for image_id,url in rows:
                path=Path(folder)/f"{image_id}.image"
                try:
                    if not _download_image(client,url,path):
                        skipped+=1;continue
                    width,height,score=_image_quality(path)
                    with engine.begin() as conn:
                        result=conn.execute(text("""UPDATE commerce.product_images SET width_px=:w,height_px=:h,
                          image_quality_score=:score WHERE image_id=:id AND url=:url
                            AND image_quality_score IS NULL"""),
                          {"w":width,"h":height,"score":score,"id":image_id,"url":url})
                    updated+=int(result.rowcount>0)
                except Exception:
                    skipped+=1
                finally:
                    path.unlink(missing_ok=True)
                if (updated+skipped)%50==0:
                    print(f"Image quality progress: {updated+skipped}/{pending}")
    print({"pending":pending,"updated":updated,"skipped":skipped})


if __name__=="__main__":
    main()
