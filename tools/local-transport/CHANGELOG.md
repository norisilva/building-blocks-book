# Changelog

## 2.0.0

- Migrated all routes, contracts, identifiers, and logs to English.
- Added bilingual documentation in English and Brazilian Portuguese.
- Added a total request-body deadline of 10 s, a shared 2 s storage wait budget and a health-shaped 503 on `/health`.
- Added CloudEvents validation on publish, strict subscription payloads and 405 with `Allow`.
- Changed: one HTTP status per problem code; a non-object JSON body, `null` included, answers 400 on every route.
- Changed: the `published` counter is computed from storage and survives a restart.
- Fixed: a path, query or `Content-Length` number that is not 1 to 18 ASCII digits answers 422 or 400, never 500.
- Added: `SIGTERM` triggers the same graceful shutdown as `Ctrl+C`, and the shutdown now closes the storage, which releases pending long polls.
- Completed the OpenAPI 3.1 contract and added a contract test against the real server.
- Added: `SIGBREAK` (`Ctrl+Break` on Windows) triggers the same graceful shutdown as `SIGTERM`, with exit code `0`.
- Fixed: a `TRANSPORT_PORT` that is not plain ASCII digits logs one error line and exits with code `2`, never a traceback.
- Fixed: a `Content-Length` above the limit answers 413 at once, without waiting for the body.
- Changed: `data` together with `data_base64`, or a `data_base64` that is not base64, answers 400 `invalid-event`.
- Changed: a receipt repeated in one ack is confirmed once and no longer also listed under `unknown`.
- Documented the `invalid-request` problem code in the error table.
- Added: `POST /v1/topics/{topic}/subscriptions/{subscription}/extensions` moves the lease deadline of the given receipts without spending a delivery and lists the ones no longer leased under `expired`.
