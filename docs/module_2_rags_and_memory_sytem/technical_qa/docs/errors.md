# Errors
The Acme API uses conventional HTTP status codes and a JSON error body with `code` and `message`.

## Error codes
- E4012: invalid or missing API key (HTTP 401). Check the Authorization header.
- E4290: rate limit exceeded (HTTP 429). Retry after the number of seconds in the `Retry-After` header.
- E4220: card declined (HTTP 402). Ask the customer to use a different payment method.
- E5000: internal error (HTTP 500). Safe to retry with the same idempotency key.

## Idempotency
Send an `Idempotency-Key` header on POST requests so retries never create duplicate charges. Keys are remembered for 24 hours.
