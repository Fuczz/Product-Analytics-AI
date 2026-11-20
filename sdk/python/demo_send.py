"""Send a short commerce event sample to the local FastAPI endpoint."""
from commerce_sdk import CommerceAnalytics

sdk=CommerceAnalytics()
for event,props in [
    ("page_view",{"page":"storefront"}),
    ("view_product",{"product_id":"sample-product"}),
    ("add_to_cart",{"product_id":"sample-product","quantity":1}),
    ("begin_checkout",{}),
    ("purchase",{"order_id":"sample-order","value":245000,"currency":"VND"}),
]:
    sdk.track(event,props)
print(sdk.flush())
