# Tachograph driver profile

!profile and !profile @Driver display the front of the driver card. View Back and View Front update the same Discord message, reload the driver's existing credited mileage and retain the displayed driver's identity. Persistent button routing is registered at startup.

Use /change country country:Australia with autocomplete, or !change country Australia. England is only an example; each driver enters their own country. /country and !country remain supported aliases. Use CLEAR to remove the selection. Country is self-reported and is independent of account verification. Empty values show NOT SET.

The additive driver_card_preferences table stores country and truck by Discord user ID. Truck allocation is serialised with a PostgreSQL transaction advisory lock, chooses randomly among the least-used available models, and never overwrites an existing assignment. Existing linked drivers are allocated on startup and new links within five minutes. Opening a profile allocates immediately if necessary. This table has no membership deletion cascade.

Deploy this change on top of fix/dual-provider-mileage-desktop. It uses that branch's existing profile data reader and does not recalculate mileage. The schema is created idempotently during startup. Discord slash commands sync through the existing startup flow. discord.py 2.4 or later is required for persistent dynamic buttons.

The artwork is in assets/tachograph. The renderer loads the shield and country archives directly, avoiding a runtime extraction step. Truck artwork remains the generated portrait set. Steam display names are cached separately from verification in driver_card_steam_names, retrieved from the matched Steam Community profile ID. Names refresh with the provider-name task; failed or private profile lookups retain the cache and display Name unavailable if no name has been retrieved. Numeric IDs remain internal. Drivers Hub shows Not linked until a supported account source supplies it.

Validation: pytest tests includes rendering rank boundaries, every truck, both shield states, country image dimensions, saved allocation reuse, balanced allocation and button reconstruction after restart. Live PostgreSQL migration and an actual Discord round trip still require deployment verification.


The approved front displays credited Trucky Race mileage in its existing TRUCKY RACE counter. Front/Back is the only card navigation; there is no separate Race view or button.

On startup and every five minutes, when the existing linked Trucky mileage feature is enabled in production, Race roles mirror the Real rank, achievement and Hall of Fame thresholds. These are separate roles with a Race Mileage suffix and no permissions. Only the highest Race rank and Hall tier are retained; earned Race achievements are cumulative and persisted. Role IDs and earned records use additive driver_race_role_map and driver_race_achievements tables. The worker uses a PostgreSQL advisory lock to prevent duplicate setup during deployment overlap. It never modifies existing Real roles, mileage totals, Real career records or Company Mods access. The 40,000 Real OR 60,000 Trucky Race Company Mods rule remains under its existing implementation.

TrucksBook and Trucky names come from their linked records. Discord uses the member display name. Steam shows its cached profile name rather than the numeric ID. The Drivers Hub row remains Not linked until an authenticated Hub identity integration is available.


Profile refinements: current rank uses a cyan silhouette glow on both faces. Earned milestones use their distinct supplied insignias; locked milestones remain grey with a lock. The map and wolf use feathered screen blending over the original background. The company role field selects actual company job titles and ignores decorative divider roles. Linked TrucksBook and Trucky display names refresh at startup and every 15 minutes using stable account IDs; failed lookups retain the last known name. Discord display names are read live at each render. These display refreshes never relink or reverify an identity and never write mileage totals.

Slash commands retry every minute until successful. Global duplicate removal restores in-memory command definitions even on an API failure, preserving register, myregistration and change country across reconnects. Discord authorisation and channel/role permissions are still enforced.


Additional presentation corrections: the front displays the highest permanently earned club (40K Mileage, 100K Centurion, 250K Veteran, 500K Elite, 750K Horizon Elite, 1M Immortal). Its driver shield is contained inside the status panel. Back Career Record values and progress totals are centred. Permanent achievements use six separate 74-pixel slots with fitted insignias, clipped glow and centred labels. All 22 locked shields derive from their complete unlocked silhouettes, with grayscale treatment and a separate padlock; they retain the full outer frame. The Steam display-name cache is additive and matched to the currently verified Steam ID on every read; name refreshes cannot relink or reverify accounts.


Driver truck preferences: /change truck (with fleet-name autocomplete) and !change truck Volvo FH6 let registered drivers select one of the installed fleet scenes. The command updates the invoking driver's truck_key and retains a compatible trailer (otherwise the truck's default); country, career data and mileage are untouched. Random balanced allocation remains the initial default. A chosen truck is retained across refreshes, restarts and membership changes until the driver explicitly chooses another truck. Invalid names cannot become asset paths.

Trailer preferences: /change trailer (compatible autocomplete) or !change trailer <trailer key or full name> selects the complete fleet scene for that truck. Use auto to restore its default; specialist low-loaders offer only rendered cargo combinations, recovery trucks retain their fixed underlift setup. Changing trailer affects the artwork on every Legacy provider front and Career Record, not real deliveries, mileage or ranks. The signed Drivers Hub preferences API returns trailerKey, trailerLabel, availableTrailers, and trailersByTruck. Older clients omitting trailerKey preserve a compatible current selection.

The front club insignia now has a dedicated dark plaque, cyan halo and brighter fitted artwork. Its mileage and club labels are centred directly beneath the emblem within the same plaque.


Guided private onboarding now uses A&T-branded embeds and the company logo. A durable per-driver/per-room flow sends the welcome, Steam stage, Steam outcome and tracker stage, then the confirmation stage as prerequisites change. Repeated status refreshes do not resend the same stage. Steam failure notifications are deduplicated by authentication-state hash and outcome; no login URL, nonce or credential is recorded in the flow table. Requests without a recognised state cannot be attributed to a driver and are rejected without sending a Discord message. Existing verification and mileage policy stays in the identity modules. Completion points to !profile, /change country, /change truck, /change trailer and /myregistration.

Management /unlink accepts a selected driver mention/user ID or private registration channel ID, and requires an explicit account selection. Only the guild owner and recognised owner/co-owner/Management roles pass the runtime check; slash defaults additionally require Manage Server (a server administrator may grant the Management role command access in Discord Integrations). Staff see a private, two-minute confirmation, and authorisation is checked again on button use. Steam unlink also removes tracking links to prevent ownership evidence remaining attached to a replaced Steam identity. Current identities/claims are detached, outstanding Steam logins invalidated when applicable, and a full pre-change identity snapshot is saved to driver_account_unlink_audit. Earned mileage, jobs, achievements, ranks and card preferences are never deleted or moved. Legacy TrucksBook routing is retired using a reserved placeholder; the static historical name fallback rejects detached accounts. Historical identity/credit evidence remains intact. Successful explicit re-linking must use the existing registration and ownership flow.


### Independent edition artwork

Each compatible selected truck and trailer has four complete road scenes:
Nordic Legacy (Combined), Northstar Roadbook (TrucksBook), Ember Velocity
(Trucky), and Convoy Vanguard (HaulMP). The selected rig is preserved while
the road geometry, viewpoint, environment and lighting change with the
edition. The original scene includes the tractor, trailer/cargo, wheel
contact and reflections. The card renderer never places a detached vehicle
over a different road. The edition matrix is validated before release;
if an asset is unexpectedly absent, the renderer uses the already-approved
complete scene of that exact rig rather than a different truck or trailer.
Individual provider and Combined data and badge rules are unchanged.

The front connection labels are deliberately uniform: CONNECTED for an existing
link, NOT CONNECTED for no link, PENDING for an unconfirmed request, and
UNAVAILABLE for an unreliable connection-status read. This is display-only;
the provider verification rules and the HaulMP public-only ownership and
mileage-credit disclaimer still apply, and are visible in detailed views.
Each edition's metadata rail and stat plaques have matching engraved artwork
without a competing photographic road.

Card faces share a high-contrast upright data type system, consistently spaced
identity fields, wrapped names/roles and full-size mileage values. HaulMP is
labelled as a dedicated separate mileage tracker on the front; ownership and
credit evidence stay in the detailed view. No credit or progression rules change.

Staff titles on all Tacho editions are read from current Discord roles, with
explicit A&T owner, general manager, department managers and team titles.
The highest job is shown first, actual additional roles appear on the card
and in Career Details; membership, mileage, badges and website permissions
are unaffected. Staff assignments are reflected on the next profile view
and in recently cached public cards when roles change.

In an existing driver's private VERIFY room, the A&T Owner, A&T General
Manager, Recruitment Manager or Recruitment Team may type `!skipnumber`
to approve Step 5. The applicant must have a persisted, uniquely assigned
driver number, verified Steam, accepted application/current access and every
selected platform linked or skipped with at least one connected account.
The approval is bound to the exact room, Steam identity, selected accounts
and number and rechecked under the registration lock. Only the applicant's
own `!finishlinking` completes onboarding. Staff approval creates no provider
ownership, credit, achievement, number allocation or role change. A receipt
completed solely through this exception cannot authorize TrucksBook mileage.
