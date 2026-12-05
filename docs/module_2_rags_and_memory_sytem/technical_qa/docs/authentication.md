# Authentication
Every request to the Acme API must include your secret key in the Authorization header.

## Getting an API key
Open the dashboard, go to Developers > API Keys, and click Create key. Keys that start with `sk_test_` work in the sandbox; keys that start with `sk_live_` move real money. Never commit keys to source control.

## Sending the key
Send `Authorization: Bearer sk_test_...` with every request. Requests without a valid key return error E4012 with HTTP status 401.
