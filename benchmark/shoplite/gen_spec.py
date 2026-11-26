import copy
import sys

import yaml


def build(v2: bool) -> dict:
    stock = "quantity_in_stock" if v2 else "stock"
    err = {"description": "Validation error", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
    nf = {"description": "Not found", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
    conflict = {"description": "Conflict", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
    unproc = {"description": "Business rule violated", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
    pid = {"name": "productId", "in": "path", "required": True, "schema": {"type": "integer"}}
    product_in = {
        "type": "object", "required": ["name", "price", "category"],
        "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 80, "example": "Kobzar"},
            "price": {"type": "number", "minimum": 0, "example": 250.0},
            "category": {"$ref": "#/components/schemas/Category"},
            stock: {"type": "integer", "minimum": 0, "example": 100, "description": "Units available in the warehouse."},
        },
    }
    if v2:
        product_in["properties"]["description"] = {"type": "string"}
    product = copy.deepcopy(product_in)
    product["required"] = ["id", "name", "price", "category", stock]
    product["properties"]["id"] = {"type": "integer"}
    if v2:
        product["required"].append("description")
    user_in = {"type": "object", "required": ["username", "email"] + (["country"] if v2 else []),
               "properties": {"username": {"type": "string", "minLength": 3, "maxLength": 20},
                              "email": {"type": "string", "format": "email"},
                              "age": {"type": "integer", "example": 30}}}
    if v2:
        user_in["properties"]["country"] = {"type": "string", "minLength": 2, "maxLength": 2}
    user = copy.deepcopy(user_in)
    user["required"] = ["id", "username", "email"]
    user["properties"]["id"] = {"type": "integer"}
    user["properties"]["age"] = {"type": "integer", "nullable": True}
    order = {"type": "object", "required": ["id", "cart_id", "status", "total", "shipping"],
             "properties": {"id": {"type": "integer"}, "cart_id": {"type": "integer"},
                            "status": {"type": "string", "enum": ["new", "paid", "shipped", "cancelled"]},
                            "total": {"type": "number"}, "shipping": {"type": "string", "enum": ["standard", "express"]},
                            "promo_code": {"type": "string", "nullable": True}}}
    cart = {"type": "object", "required": ["id", "user_id", "items", "total"],
            "properties": {"id": {"type": "integer"}, "user_id": {"type": "integer"}, "total": {"type": "number"},
                           "items": {"type": "array", "items": {"type": "object", "required": ["product_id", "quantity", "price"],
                                     "properties": {"product_id": {"type": "integer"}, "quantity": {"type": "integer"},
                                                    "price": {"type": "number"}}}}}}

    def js(ref):
        return {"application/json": {"schema": {"$ref": f"#/components/schemas/{ref}"}}}

    paths = {
        "/products": {
            "get": {"operationId": "listProducts", "summary": "List products",
                    "parameters": [{"name": "limit", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": 50 if v2 else 100}},
                                   {"name": "offset", "in": "query", "schema": {"type": "integer", "minimum": 0}},
                                   {"name": "category", "in": "query", "schema": {"$ref": "#/components/schemas/Category"}}],
                    "responses": {"200": {"description": "Page of products", "content": {"application/json": {"schema": {
                        "type": "object", "required": ["items", "total", "pages"],
                        "properties": {"items": {"type": "array", "items": {"$ref": "#/components/schemas/Product"}},
                                       "total": {"type": "integer"}, "pages": {"type": "integer"}}}}}}, "400": err}},
            "post": {"operationId": "createProduct", "summary": "Create a product",
                     "requestBody": {"required": True, "content": js("ProductInput")},
                     "responses": {"201": {"description": "Created", "content": js("Product")}, "400": err}},
        },
        "/products/{productId}": {
            "get": {"operationId": "getProduct", "parameters": [pid],
                    "responses": {"200": {"description": "Product", "content": js("Product")}, "400": err, "404": nf}},
            "put": {"operationId": "updateProduct", "parameters": [pid], "requestBody": {"required": True, "content": js("ProductInput")},
                    "responses": {"200": {"description": "Updated", "content": js("Product")}, "400": err, "404": nf}},
            "delete": {"operationId": "deleteProduct", "parameters": [pid],
                       "responses": {"204": {"description": "Deleted"}, "400": err, "404": nf}},
        },
        "/users": {
            "post": {"operationId": "createUser", "requestBody": {"required": True, "content": js("UserInput")},
                     "responses": {"201": {"description": "Created", "content": js("User")}, "400": err, "409": conflict, "422": unproc}},
        },
        "/users/{userId}": {
            "get": {"operationId": "getUser", "parameters": [{"name": "userId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                    "responses": {"200": {"description": "User", "content": js("User")}, "400": err, "404": nf}},
        },
        "/carts": {
            "post": {"operationId": "createCart", "requestBody": {"required": True, "content": {"application/json": {"schema": {
                "type": "object", "required": ["user_id"], "properties": {"user_id": {"type": "integer"}}}}}},
                     "responses": {"201": {"description": "Created", "content": js("Cart")}, "400": err, "404": nf}},
        },
        "/carts/{cartId}": {
            "get": {"operationId": "getCart", "parameters": [{"name": "cartId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                    "responses": {"200": {"description": "Cart", "content": js("Cart")}, "400": err, "404": nf}},
            "delete": {"operationId": "deleteCart", "parameters": [{"name": "cartId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                       "responses": {"204": {"description": "Deleted"}, "400": err, "404": nf}},
        },
        "/carts/{cartId}/items": {
            "post": {"operationId": "addCartItem", "parameters": [{"name": "cartId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                     "requestBody": {"required": True, "content": {"application/json": {"schema": {
                         "type": "object", "required": ["product_id", "quantity"],
                         "properties": {"product_id": {"type": "integer"}, "quantity": {"type": "integer", "minimum": 1, "example": 2}}}}}},
                     "responses": {"201": {"description": "Item added", "content": js("Cart")}, "400": err, "404": nf, "409": conflict}},
        },
        "/orders": {
            "post": {"operationId": "createOrder", "requestBody": {"required": True, "content": {"application/json": {"schema": {
                "type": "object", "required": ["cart_id", "shipping"],
                "properties": {"cart_id": {"type": "integer"}, "shipping": {"type": "string", "enum": ["standard", "express"]},
                               "promo_code": {"type": "string"}}}}}},
                     "responses": {"201": {"description": "Order created", "content": js("Order")}, "400": err, "404": nf,
                                   "409": conflict, "422": unproc}},
        },
        "/orders/{orderId}": {
            "get": {"operationId": "getOrder", "parameters": [{"name": "orderId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                    "responses": {"200": {"description": "Order", "content": js("Order")}, "400": err, "404": nf}},
        },
    }
    if not v2:
        paths["/orders"]["get"] = {"operationId": "listOrders",
                                   "parameters": [{"name": "status", "in": "query", "schema": {"type": "string", "enum": ["new", "paid", "shipped", "cancelled"]}}],
                                   "responses": {"200": {"description": "Orders", "content": {"application/json": {"schema": {
                                       "type": "object", "required": ["items", "total"],
                                       "properties": {"items": {"type": "array", "items": {"$ref": "#/components/schemas/Order"}},
                                                      "total": {"type": "integer"}}}}}}, "400": err}}
    else:
        paths["/orders/{orderId}/cancel"] = {"post": {"operationId": "cancelOrder",
            "parameters": [{"name": "orderId", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "responses": {"200": {"description": "Cancelled", "content": js("Order")}, "400": err, "404": nf, "409": conflict}}}

    return {
        "openapi": "3.0.3",
        "info": {"title": "ShopLite", "version": "2.0.0" if v2 else "1.0.0",
                 "description": "Business rules are described in docs/shoplite.md."},
        "servers": [{"url": "http://127.0.0.1:8101"}],
        "paths": paths,
        "components": {"schemas": {
            "Category": {"type": "string", "enum": ["books", "electronics", "toys"]},
            "ProductInput": product_in, "Product": product, "UserInput": user_in, "User": user,
            "Cart": cart, "Order": order,
            "Error": {"type": "object", "required": ["error"], "properties": {"error": {"type": "string"}}},
        }},
    }


if __name__ == "__main__":
    for v2, name in ((False, "openapi_v1.yaml"), (True, "openapi_v2.yaml")):
        with open(name, "w") as fh:
            yaml.safe_dump(build(v2), fh, sort_keys=False, allow_unicode=True)
    print("ok", file=sys.stderr)
