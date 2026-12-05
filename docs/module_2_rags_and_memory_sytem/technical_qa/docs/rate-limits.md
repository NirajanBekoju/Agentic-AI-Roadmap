# Rate limits
The API allows 100 requests per minute per secret key in live mode and 25 requests per minute in test mode.

## When you hit the limit
Requests over the limit return HTTP 429 with error E4290 and a `Retry-After` header. Use exponential backoff with jitter. For higher limits, contact support with your expected traffic.
