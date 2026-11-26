import os
import re
import sys
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from benchlib import bug_enabled, error, instrument, read_json, trigger  # noqa: E402

V2 = os.environ.get("API_VERSION", "1") == "2"
STOCK = "quantity_in_stock" if V2 else "stock"
LIMIT_MAX = 50 if V2 else 100
PROMO_MIN = 100 if V2 else 50
CATEGORIES = ["books", "electronics", "toys"]
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")

app = FastAPI(title="ShopLite", openapi_url=None, docs_url=None, redoc_url=None)
instrument(app)

db: dict = {}


def reset() -> None:
    db.clear()
    db.update(products={}, users={}, carts={}, orders={}, deleted_carts=set(), seq=0)


reset()
app.state.reset = reset


def next_id() -> int:
    db["seq"] += 1
    return db["seq"]


def is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def parse_int(value, default=None):
    if value is None:
        return default, None
    try:
        return int(value), None
    except ValueError:
        return None, error(400, f"'{value}' is not an integer")


# Товари
def validate_product(body, partial=False):
    if not isinstance(body, dict):
        return error(400, "Body must be a JSON object")
    required = ["name", "price", "category"]
    for f in required:
        if f not in body and not partial:
            return error(400, f"'{f}' is required")
    for f in ("name", "price", "category"):
        if f in body and body[f] is None:
            return error(400, f"{f} must not be null")
    name = body.get("name")
    if name is not None and (not isinstance(name, str) or not 1 <= len(name) <= 80):
        return error(400, "name must be a string of 1..80 characters")
    price = body.get("price")
    if price is not None:
        if not is_num(price):
            return error(400, "price must be a number")
        if price < 0:
            if not bug_enabled("B3"):
                return error(400, "price must be >= 0")
    category = body.get("category")
    if category is not None and category not in CATEGORIES:
        return error(400, f"category must be one of {CATEGORIES}")
    if STOCK in body and (not is_int(body[STOCK]) or body[STOCK] < 0):
        return error(400, f"{STOCK} must be a non-negative integer")
    if V2 and "description" in body and not isinstance(body["description"], str):
        return error(400, "description must be a string")
    return None


@app.get("/products")
async def list_products(request: Request):
    q = request.query_params
    limit, err = parse_int(q.get("limit"), 20)
    if err:
        return err
    offset, err = parse_int(q.get("offset"), 0)
    if err:
        return err
    category = q.get("category")
    items = list(db["products"].values())
    if category is not None:
        index = {c: i for i, c in enumerate(CATEGORIES)}
        if category not in index:
            if bug_enabled("B2"):
                trigger(request, "B2")
                index[category]  # KeyError -> 500
            return error(400, f"category must be one of {CATEGORIES}")
        items = [p for p in items if p["category"] == category]
    if limit == 0 and bug_enabled("B1"):
        trigger(request, "B1")
        pages = len(items) // limit  # ZeroDivisionError -> 500
    if not 1 <= limit <= LIMIT_MAX:
        return error(400, f"limit must be between 1 and {LIMIT_MAX}")
    if offset < 0:
        return error(400, "offset must be >= 0")
    pages = (len(items) + limit - 1) // limit
    page = [{k: v for k, v in p.items() if k != "_stale_name"} for p in items[offset: offset + limit]]
    if any(p["price"] < 0 for p in page):
        trigger(request, "B3")  # ефект B3 видно у списках
    return {"items": page, "total": len(items), "pages": pages}


@app.post("/products")
async def create_product(request: Request):
    body, err = await read_json(request)
    if err:
        return err
    err = validate_product(body)
    if err:
        return err
    if body["price"] < 0:
        trigger(request, "B3")
    pid = next_id()
    product = {"id": pid, "name": body["name"], "price": body["price"], "category": body["category"],
               STOCK: body.get(STOCK, 0)}
    if V2:
        product["description"] = body.get("description", "")
    db["products"][pid] = product
    return JSONResponse(product, status_code=201)


def _product(pid_raw):
    pid, err = parse_int(pid_raw)
    if err:
        return None, err
    product = db["products"].get(pid)
    if product is None:
        return None, error(404, "Product not found")
    return product, None


@app.get("/products/{productId}")
async def get_product(productId: str, request: Request):
    product, err = _product(productId)
    if err:
        return err
    if product["price"] < 0:
        trigger(request, "B3")
    if product.get("_stale_name") is not None:
        trigger(request, "B4")
        product = {k: v for k, v in product.items() if k != "_stale_name"}
    return product


@app.put("/products/{productId}")
async def update_product(productId: str, request: Request):
    product, err = _product(productId)
    if err:
        return err
    body, err = await read_json(request)
    if err:
        return err
    err = validate_product(body)
    if err:
        return err
    if body["price"] < 0:
        trigger(request, "B3")
    updated = {**product, "name": body["name"], "price": body["price"], "category": body["category"],
               STOCK: body.get(STOCK, product.get(STOCK, 0))}
    updated.pop("_stale_name", None)
    if bug_enabled("B4") and body["name"] != product["name"]:
        stored = {**updated, "name": product["name"], "_stale_name": body["name"]}  # зміна назви тихо втрачається
        db["products"][product["id"]] = stored
    else:
        db["products"][product["id"]] = updated
    return updated


@app.delete("/products/{productId}")
async def delete_product(productId: str):
    product, err = _product(productId)
    if err:
        return err
    del db["products"][product["id"]]
    return Response(status_code=204)


# Користувачі
@app.post("/users")
async def create_user(request: Request):
    body, err = await read_json(request)
    if err:
        return err
    if not isinstance(body, dict):
        return error(400, "Body must be a JSON object")
    for f in ["username", "email"] + (["country"] if V2 else []):
        if f not in body:
            return error(400, f"'{f}' is required")
    username, email = body["username"], body["email"]
    if not isinstance(username, str) or not 3 <= len(username) <= 20:
        return error(400, "username must be 3..20 characters")
    if not isinstance(email, str):
        return error(400, "email must be a string")
    if not EMAIL_RE.match(email):
        if bug_enabled("B6"):
            trigger(request, "B6")
        else:
            return error(400, "email is not valid")
    age = body.get("age")
    if "age" in body:
        if not is_int(age):
            return error(400, "age must be an integer")
        if age < 13:
            return error(422, "users must be at least 13 years old")
    if V2 and (not isinstance(body["country"], str) or len(body["country"]) != 2):
        return error(400, "country must be an ISO 3166-1 alpha-2 code")
    if any(u["username"] == username for u in db["users"].values()):
        if bug_enabled("B5"):
            trigger(request, "B5")
        else:
            return error(409, "username already taken")
    uid = next_id()
    user = {"id": uid, "username": username, "email": email, "age": age}
    if V2:
        user["country"] = body["country"]
    db["users"][uid] = user
    return JSONResponse(user, status_code=201)


@app.get("/users/{userId}")
async def get_user(userId: str, request: Request):
    uid, err = parse_int(userId)
    if err:
        return err
    user = db["users"].get(uid)
    if user is None:
        return error(404, "User not found")
    if bug_enabled("B7"):
        trigger(request, "B7")
        user = {("mail" if k == "email" else k): v for k, v in user.items()}
    return user


# Кошики
def cart_view(cart):
    total = sum(i["price"] * i["quantity"] for i in cart["items"])
    return {**cart, "total": round(total, 2)}


@app.post("/carts")
async def create_cart(request: Request):
    body, err = await read_json(request)
    if err:
        return err
    if not isinstance(body, dict) or "user_id" not in body:
        return error(400, "'user_id' is required")
    if not is_int(body["user_id"]):
        return error(400, "user_id must be an integer")
    if body["user_id"] not in db["users"]:
        return error(404, "User not found")
    cid = next_id()
    db["carts"][cid] = {"id": cid, "user_id": body["user_id"], "items": []}
    return JSONResponse(cart_view(db["carts"][cid]), status_code=201)


def _cart(cid_raw, request=None):
    cid, err = parse_int(cid_raw)
    if err:
        return None, err
    if cid in db["deleted_carts"] and request is not None:
        trigger(request, "B9")
    cart = db["carts"].get(cid)
    if cart is None:
        return None, error(404, "Cart not found")
    return cart, None


@app.get("/carts/{cartId}")
async def get_cart(cartId: str, request: Request):
    cart, err = _cart(cartId, request)
    if err:
        return err
    return cart_view(cart)


@app.delete("/carts/{cartId}")
async def delete_cart(cartId: str):
    cart, err = _cart(cartId)
    if err:
        return err
    if bug_enabled("B9"):
        db["deleted_carts"].add(cart["id"])  # повідомляє про видалення, але запис залишається
    else:
        del db["carts"][cart["id"]]
    return Response(status_code=204)


@app.post("/carts/{cartId}/items")
async def add_item(cartId: str, request: Request):
    cart, err = _cart(cartId)
    if err:
        return err
    body, err = await read_json(request)
    if err:
        return err
    if not isinstance(body, dict):
        return error(400, "Body must be a JSON object")
    for f in ("product_id", "quantity"):
        if f not in body:
            return error(400, f"'{f}' is required")
    if not is_int(body["product_id"]) or not is_int(body["quantity"]):
        return error(400, "product_id and quantity must be integers")
    qty = body["quantity"]
    upper = 50 if bug_enabled("B8") else 10
    if not 1 <= qty <= upper:
        return error(400, "quantity must be between 1 and 10")
    if qty > 10:
        trigger(request, "B8")
    product = db["products"].get(body["product_id"])
    if product is None:
        return error(404, "Product not found")
    if qty > product.get(STOCK, 0) and qty <= 10:
        return error(409, "Not enough stock")
    cart["items"].append({"product_id": product["id"], "quantity": qty, "price": product["price"]})
    return JSONResponse(cart_view(cart), status_code=201)


# Замовлення
@app.post("/orders")
async def create_order(request: Request):
    body, err = await read_json(request)
    if err:
        return err
    if not isinstance(body, dict):
        return error(400, "Body must be a JSON object")
    for f in ("cart_id", "shipping"):
        if f not in body:
            return error(400, f"'{f}' is required")
    if not is_int(body["cart_id"]):
        return error(400, "cart_id must be an integer")
    if body["shipping"] not in ("standard", "express"):
        return error(400, "shipping must be 'standard' or 'express'")
    promo = body.get("promo_code")
    if promo is not None and not isinstance(promo, str):
        return error(400, "promo_code must be a string")
    cart = db["carts"].get(body["cart_id"])
    if cart is None or cart["id"] in db["deleted_carts"]:
        return error(404, "Cart not found")
    if not cart["items"]:
        return error(409, "Cart is empty")
    total = cart_view(cart)["total"]
    if promo and total < PROMO_MIN:
        if bug_enabled("B10"):
            trigger(request, "B10")
        else:
            return error(422, f"promo codes require a cart total of at least {PROMO_MIN}")
    if promo:
        total = round(total * 0.9, 2)
    oid = next_id()
    order = {"id": oid, "cart_id": cart["id"], "status": "new", "total": total, "shipping": body["shipping"],
             "promo_code": promo}
    db["orders"][oid] = order
    if bug_enabled("B11"):
        trigger(request, "B11")
        return JSONResponse(order, status_code=202)
    return JSONResponse(order, status_code=201)


@app.get("/orders/{orderId}")
async def get_order(orderId: str, request: Request):
    oid, err = parse_int(orderId)
    if err:
        return err
    order = db["orders"].get(oid)
    if order is None:
        return error(404, "Order not found")
    if bug_enabled("B12"):
        trigger(request, "B12")
        return {**order, "total": str(order["total"])}
    return order


if not V2:
    @app.get("/orders")
    async def list_orders(request: Request):
        status = request.query_params.get("status")
        if status is not None and status not in ("new", "paid", "shipped", "cancelled"):
            return error(400, "unknown status")
        items = [o for o in db["orders"].values() if status is None or o["status"] == status]
        return {"items": items, "total": len(items)}
else:
    @app.post("/orders/{orderId}/cancel")
    async def cancel_order(orderId: str):
        oid, err = parse_int(orderId)
        if err:
            return err
        order = db["orders"].get(oid)
        if order is None:
            return error(404, "Order not found")
        if order["status"] != "new":
            return error(409, "Only new orders can be cancelled")
        order["status"] = "cancelled"
        return order
