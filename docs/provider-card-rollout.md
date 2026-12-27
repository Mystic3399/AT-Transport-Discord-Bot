# Provider Tacho Cards and accepted-app onboarding

## Rollout: do not interrupt the existing mileage worker

This branch is based on exact deployed revision b6ea4a01ed58a0edcafa7c1682e4afe1f320b5d4. It does not change automatic mileage credit, Combined deduplication, historical correction batches, race thresholds, or permanent badge logic. Independent source cards read original verified provider observations and archived lower cross-provider rows; they do not award miles or sum into Combined.

For the initial signed smoke release keep AT_PROVIDER_CARDS_ENABLED, AT_ACCEPTED_APPLICATION_ONBOARDING_ENABLED, AT_SEQUENTIAL_ONBOARDING_ENABLED, AT_WEBSITE_ONBOARDING_ELIGIBILITY_ENABLED, and AT_HAULMP_STAFF_REVIEW_ENABLED unset/off. The existing legacy profile and !confirm behaviour remain. AT_ONBOARDING_SIGNED_PROBE_ENABLED=YES opts into one startup request for a fixed future synthetic Discord ID. Existing signed bridge secret stays inside runtime; only logs HTTP status and expected-false boolean, not raw response, signature, ID, or credentials. The site route must be separately enabled and verified. The probe refuses to run if an onboarding activation flag is on.

Follow docs/mileage-release-checklist.md: preserve existing service/environment/project, approved database fingerprint and owner approval ref. AT_V2_REGISTRATION_APPROVED_COMMIT must equal the exact resulting reviewed production commit SHA when deployed. Verify release SHA, successful existing mileage workers, replay/held/duplicate counts and company totals. Historical correction hooks remain disarmed.

After signed website eligibility HTTP 200 false smoke and explicit staging verification, disable probe and separately enable accepted app + sequential + website eligibility + provider cards together. The website endpoint accepts only verified linked Discord identity on an active website account with latest accepted application. Generic denial guidance asks user to sign into Drivers Hub, link Discord privately, and retry; no disclosure of actual application status. Existing current Driver/owner can return to private account linking without starting a new application. The manual fallback is explicitly configured staff-assigned acceptance role, never self-assigned Want to Join.

## Onboarding

Six visual steps: mandatory Steam; optional TrucksBook, Trucky and HaulMP in order; !skip only on optional platform stages; independently verified source required; reserve SQLite driver number with $getnumber; !finishlinking only. Old !confirm alias cannot bypass the new sequence. Number reservation alone grants no role and changes no nickname. Existing authoritative number is reused. Final role handoff adds Driver before removing Want to Join, after rechecking same session, current website acceptance, verified identity/source, assigned number and restrictions. Owners are protected from unlink and role changes; ephemeral /onboardingpreview step:1–6 displays synthetic guides without changes.

## HaulMP

One no-credential GET each to user-provided public A&T company endpoints returned HTTP200 JSON:
- /api/public/vtcs/ATransportLtd: stable member IDs and joined_at, company aggregate distance_km and deliveries; no Steam or Discord ownership assertion.
- /api/public/company/ATransportLtd: roster IDs, joinedAt, kmTotal/km30, deliveriesTotal/deliveries30; bounded recent deliveries with immutable job ID, driver ID, origin, destination, cargo, km, status, at. No complete history or independent identity proof.

The unofficial endpoint inventory is not a supported third-party API contract. Provider-roster mileage is not confirmed A&T-only vs lifetime and is not eligible Combined credit. Pure parser uses pinned company ID, exact roster ID, explicit km conversion, rejects contradictory IDs/counters, filters pre-join and unrelated driver records. Miles Driven remains unavailable pending authoritative scope and independent stable identity; no automatic forum scraping or matching by name.

User-supplied Companion SDK 1.2 was inspected statically only: same-user local Windows read-only pipe, persistent hello.player.user_id account UUID, player.id session-only, not a remote server-signed identity assertion. Normal telemetry from SCS; companion adds courier/truck/coach run grouping and finish semantics. Local UUID is a linking lead, not ownership proof. Staff review remains disabled until explicitly approved reviewer and independent signed-in identity evidence procedure, exact roster-ID namespace validation and fresh membership checks. Forum handle or exact public profile URL is a private review hint only. The reviewer must independently match stable account ID and verified Steam, never infer from displayed handle or bio alone. HaulMP-source totals are separate, never Real/Race. Combined can include only independently verified unique journeys with reliable cross-provider overlap proof; absent contract it remains unavailable. Existing 40,000 Combined Real OR 60,000 Trucky Race company mod and badge progression unchanged.

No actual driver data, live migrations, links, roles or account changes were made during local reconstruction.

## Follow-up: public roster matching and onboarding branding
The fixed no-credential public A&T VTC endpoint exposes canonical `handle` and stable member `id`, separate from display name. Company identity is pinned to the UUID observed on both public endpoints. Bare `!haulmp` now only prompts; `!haulmp YOUR_USERNAME` or the exact official forum profile URL checks a unique canonical case-normalized handle without transmitting the claimed handle to the API. Failed/unavailable or ambiguous membership checks do not record a selection. Exact membership found is saved only as ownership pending; existing bare/unvalidated selections no longer satisfy the optional onboarding stage. No ownership or mileage is assigned from a public handle. HaulMP independent ownership review remains disabled until an authorized supported identity proof exists. Other provider and role gates are unchanged.

A newly created private onboarding channel starts with one Recruitment Team banner. Successful final handoff triggers one welcome banner, with durable per-channel message IDs and nonce-based retry deduplication. Intermediate steps carry only their designed guide art, never a redundant standalone logo or thumbnail.
