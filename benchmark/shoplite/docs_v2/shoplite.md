# ShopLite API — developer guide

ShopLite is a small shop backend. The OpenAPI file describes request and
response formats; this guide describes the business rules that are enforced
by the server.

## Users

Create users with `POST /users`. Every user must provide a two-letter `country` code. The `username` must be unique: registering a
second account with an existing username returns `409 Conflict`.
Users must be at least 13 years old, so `age` below 13 is rejected with 422.
The `age` field is optional.

## Carts

A cart belongs to an existing user (`POST /carts`). Items are added with
`POST /carts/{cartId}/items`. The quantity of a single item must be between 1 and 10.
You cannot add more units than the product has in stock — the server answers
`409 Conflict` in that case.

## Orders

An order is created from a cart with `POST /orders`. An order cannot be created
from an empty cart (409). A promo code can only be applied when the cart total
is at least 100; otherwise the request is rejected with 422. A valid promo code
gives a 10% discount. Shipping is either `standard` or `express`.

## Products

Prices are in UAH. Product names are shown in the catalogue as is.

## Cancelling orders

`POST /orders/{orderId}/cancel` cancels an order. Only orders in status `new`
can be cancelled; cancelling an order in any other status returns 409.
