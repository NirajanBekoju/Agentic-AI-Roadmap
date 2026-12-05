# Webhooks
Acme sends HTTPS POST requests to your endpoint when events such as `charge.succeeded` or `charge.refunded` occur.

## Verifying signatures
Every webhook includes an `X-Acme-Signature` header. Compute an HMAC-SHA256 of the raw request body using your webhook signing secret and compare it to the header value using a constant-time comparison. Reject the request if they differ.

## Retries
If your endpoint does not return a 2xx status within 10 seconds, Acme retries with exponential backoff for up to 3 days.
