import uuid


def uniq():
    return uuid.uuid4().hex[:8]


def make_user(api, **extra):
    body = {"username": "user_" + uniq(), "email": f"{uniq()}@example.com", "age": 25, **extra}
    r = api.post("/users", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def make_product(api, **extra):
    body = {"name": "Kobzar", "price": 250.0, "category": "books", "stock": 100, **extra}
    r = api.post("/products", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def make_cart_with_item(api, price=250.0, quantity=2):
    user = make_user(api)
    product = make_product(api, price=price)
    cart = api.post("/carts", json={"user_id": user["id"]}).json()
    r = api.post(f"/carts/{cart['id']}/items", json={"product_id": product["id"], "quantity": quantity})
    assert r.status_code == 201, r.text
    return cart


def test_list_products(api):
    make_product(api)
    r = api.get("/products", params={"limit": 10})
    assert r.status_code == 200
    assert "items" in r.json()


def test_list_products_filter_by_category(api):
    r = api.get("/products", params={"category": "books"})
    assert r.status_code == 200


def test_create_product(api):
    p = make_product(api)
    assert p["name"] == "Kobzar" and p["price"] == 250.0


def test_create_product_missing_name(api):
    r = api.post("/products", json={"price": 10, "category": "books"})
    assert r.status_code == 400


def test_create_product_invalid_category(api):
    r = api.post("/products", json={"name": "X", "price": 10, "category": "food"})
    assert r.status_code == 400


def test_get_product(api):
    p = make_product(api)
    r = api.get(f"/products/{p['id']}")
    assert r.status_code == 200 and r.json()["id"] == p["id"]


def test_get_missing_product(api):
    assert api.get("/products/987654321").status_code == 404


def test_update_product(api):
    p = make_product(api)
    r = api.put(f"/products/{p['id']}", json={"name": "Kobzar 2", "price": 300.0, "category": "books", "stock": 5})
    assert r.status_code == 200 and r.json()["price"] == 300.0


def test_delete_product(api):
    p = make_product(api)
    assert api.delete(f"/products/{p['id']}").status_code == 204
    assert api.get(f"/products/{p['id']}").status_code == 404


def test_create_user(api):
    u = make_user(api)
    assert "id" in u


def test_create_user_duplicate_username(api):
    u = make_user(api)
    r = api.post("/users", json={"username": u["username"], "email": f"{uniq()}@example.com"})
    assert r.status_code == 409


def test_create_user_too_young(api):
    r = api.post("/users", json={"username": "kid_" + uniq(), "email": f"{uniq()}@example.com", "age": 10})
    assert r.status_code == 422


def test_get_user(api):
    u = make_user(api)
    r = api.get(f"/users/{u['id']}")
    assert r.status_code == 200 and r.json()["username"] == u["username"]


def test_create_cart(api):
    u = make_user(api)
    r = api.post("/carts", json={"user_id": u["id"]})
    assert r.status_code == 201 and r.json()["items"] == []


def test_create_cart_unknown_user(api):
    assert api.post("/carts", json={"user_id": 987654321}).status_code == 404


def test_add_item(api):
    cart = make_cart_with_item(api)
    r = api.get(f"/carts/{cart['id']}")
    assert r.status_code == 200 and len(r.json()["items"]) == 1


def test_add_item_quantity_zero(api):
    u = make_user(api)
    p = make_product(api)
    cart = api.post("/carts", json={"user_id": u["id"]}).json()
    r = api.post(f"/carts/{cart['id']}/items", json={"product_id": p["id"], "quantity": 0})
    assert r.status_code == 400


def test_add_item_more_than_stock(api):
    u = make_user(api)
    p = make_product(api, stock=1)
    cart = api.post("/carts", json={"user_id": u["id"]}).json()
    r = api.post(f"/carts/{cart['id']}/items", json={"product_id": p["id"], "quantity": 5})
    assert r.status_code == 409


def test_delete_cart(api):
    u = make_user(api)
    cart = api.post("/carts", json={"user_id": u["id"]}).json()
    assert api.delete(f"/carts/{cart['id']}").status_code == 204


def test_create_order(api):
    cart = make_cart_with_item(api)
    r = api.post("/orders", json={"cart_id": cart["id"], "shipping": "standard"})
    assert r.status_code == 201
    assert r.json()["status"] == "new"


def test_create_order_empty_cart(api):
    u = make_user(api)
    cart = api.post("/carts", json={"user_id": u["id"]}).json()
    r = api.post("/orders", json={"cart_id": cart["id"], "shipping": "standard"})
    assert r.status_code == 409


def test_create_order_with_promo(api):
    cart = make_cart_with_item(api, price=250.0, quantity=1)
    r = api.post("/orders", json={"cart_id": cart["id"], "shipping": "express", "promo_code": "SALE10"})
    assert r.status_code in (200, 201, 202)
    assert r.json()["total"] == 225.0


def test_get_order(api):
    cart = make_cart_with_item(api)
    order = api.post("/orders", json={"cart_id": cart["id"], "shipping": "standard"}).json()
    r = api.get(f"/orders/{order['id']}")
    assert r.status_code == 200 and r.json()["id"] == order["id"]


def test_list_orders(api):
    r = api.get("/orders", params={"status": "new"})
    assert r.status_code == 200
