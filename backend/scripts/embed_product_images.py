"""Generate local CLIP vectors for product gallery images."""
import argparse
import json

from app.multimodal import embed_product_images, image_embedding_status


def main() -> None:
    parser=argparse.ArgumentParser()
    parser.add_argument("--all",action="store_true",help="Recompute all Cloudinary image vectors")
    parser.add_argument("--product-id",help="Process only one product UUID")
    args=parser.parse_args()
    print("Before:",json.dumps(image_embedding_status(),ensure_ascii=False))
    result=embed_product_images(product_id=args.product_id,force=args.all)
    print("Run:",json.dumps(result,ensure_ascii=False))
    print("After:",json.dumps(image_embedding_status(),ensure_ascii=False))


if __name__=="__main__":
    main()
