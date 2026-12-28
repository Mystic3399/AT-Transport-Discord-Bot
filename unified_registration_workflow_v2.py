"""Registration state is independent of job ownership and mileage eligibility."""
import os
import re

STAGING_ENVIRONMENT = '59f25900-3c94-4db1-a802-06e064d87274'
PRODUCTION_ENVIRONMENT = '72d029c5-98b4-4440-8492-8db12620d9da'
PROJECT_ID = '00313eef-3512-45ec-a4fa-fdcb815235a2'
PRODUCTION_SERVICE = '73f8817c-36be-423a-b68b-b457232cfcfd'


def enabled(environ=None):
    env = os.environ if environ is None else environ
    if env.get('RAILWAY_ENVIRONMENT_ID') == STAGING_ENVIRONMENT:
        return (env.get('AT_V2_ISOLATED_STAGING') == 'YES'
                and env.get('AT_V2_STAGING_REGISTRATION_ENABLED') == 'YES')
    # Future registration-only release. Owner approval is recorded out of band
    # before setting the approved SHA on this exact production deployment.
    # No staging/disposable flag can substitute for these production controls.
    sha = env.get('RAILWAY_GIT_COMMIT_SHA', '')
    return (env.get('RAILWAY_ENVIRONMENT_ID') == PRODUCTION_ENVIRONMENT
            and env.get('RAILWAY_PROJECT_ID') == PROJECT_ID
            and env.get('RAILWAY_SERVICE_ID') == PRODUCTION_SERVICE
            and not env.get('AT_V2_ISOLATED_STAGING')
            and not env.get('AT_V2_STAGING_REGISTRATION_ENABLED')
            and env.get('AT_V2_REGISTRATION_ENABLED') == 'YES'
            and bool(re.fullmatch(r'[0-9a-f]{40}', sha))
            and env.get('AT_V2_REGISTRATION_APPROVED_COMMIT') == sha)


def account_status(link, claim, provider=None):
    if link:
        verified = (link['verified_at'] is not None and claim
                    and claim['status'] == 'approved' and claim['ownership_confirmed']
                    and claim['provider_account_id'] == link['provider_account_id']
                    and claim['ownership_evidence_kind'] in {
                        'trucky': {'trucky_signed_job_steam_match'},
                        'trucksbook': {'trucksbook_staff_reviewed_profile_steam_mapping'},
                        None: {'trucky_signed_job_steam_match','trucksbook_staff_reviewed_profile_steam_mapping'},
                    }[provider])
        return 'Verified' if verified else 'Linked'
    return 'Pending' if claim and claim['status'] != 'rejected' else 'Not Linked'


def next_steps(view):
    """Explain the next action without changing onboarding or ownership state."""
    if view['steam_status'] != 'Verified':
        return ('**Step 1 — Verify Steam:** run `!linksteam`, open the one-time sign-in link, '
                'then return here. The registration message updates automatically. '
                '**Step 2:** link TrucksBook with `!trucksbook <profile ID>` or Trucky '
                'with `!registertrucky <account ID>`.')
    linked = [p for p, a in view['accounts'].items() if a['status'] in ('Linked', 'Verified')]
    if not linked:
        return ('**Steam verified. Next:** run `!trucksbook <profile ID>` or '
                '`!registertrucky <account ID>`. Find the numeric ID in your provider profile URL. '
                'You can link both accounts. After linking, run `!confirm` to finish and close this channel.')
    return ('**Accounts linked. Next:** run `!confirm` to finish and close this channel. '
            'You may first add the other account with `!trucksbook <profile ID>` or '
            '`!registertrucky <account ID>`. Account linking does not award mileage.')


async def state(pool, user_id):
    async with pool.acquire() as conn:
        async with conn.transaction(isolation='repeatable_read', readonly=True):
            profile = await conn.fetchrow('SELECT status FROM unified_driver_profiles WHERE discord_user_id=$1', user_id)
            session = await conn.fetchrow('SELECT * FROM unified_registration_sessions WHERE discord_user_id=$1', user_id)
            steam = await conn.fetchrow('SELECT steam_id64,verified_at FROM unified_steam_links WHERE discord_user_id=$1', user_id)
            links = await conn.fetch('SELECT * FROM unified_provider_links WHERE discord_user_id=$1', user_id)
            claims = await conn.fetch('SELECT * FROM unified_provider_claims WHERE discord_user_id=$1', user_id)
            steam_pending = await conn.fetchval('SELECT EXISTS(SELECT 1 FROM unified_steam_auth_states WHERE discord_user_id=$1 AND expires_at>NOW() AND consumed_at IS NULL)', user_id)
            import onboarding_sequence
            sequence=onboarding_sequence.enabled()
            haulmp_selected=False
            haulmp_verified=False
            skipped=()
            selection_enabled=onboarding_sequence.selection_enabled()
            selected=None
            verified_sources=()
            number=None
            staff_step5_approved=False
            automatic_finish_ready=False
            if sequence:
                from provider_cards import haulmp_requested,accounts as strict_accounts
                from haulmp_link_review import confirmable
                from driver_number_integration import assigned_number
                haulmp_selected=await haulmp_requested(conn,user_id)
                haulmp_verified=bool(haulmp_selected and session and await confirmable(conn,user_id,session['verification_channel_id']))
                skipped=await onboarding_sequence.choices(conn,user_id,session['verification_channel_id']) if session else ()
                if selection_enabled and session:
                    selected=await onboarding_sequence.effective_selection(conn,user_id,session['verification_channel_id'])
                strict=await strict_accounts(conn,user_id)
                verified_sources=tuple(p for p in ('trucksbook','trucky') if strict[p]['status']=='Verified')
                number=assigned_number(user_id)
                if selection_enabled and session and session['status']!='cancelled' and profile and profile['status']!='suspended':
                    automatic_finish_ready=await onboarding_sequence.automatic_finish_ready(
                        conn,user_id,steam,number,selected,skipped,strict,haulmp_selected)
                    staff_step5_approved=await onboarding_sequence.staff_approval_valid(
                        conn,user_id,session['verification_channel_id'],steam,number,selected,skipped,strict,haulmp_selected)
            legacy = None
            if not any(r['provider'] == 'trucksbook' for r in links):
                if await conn.fetchval("SELECT to_regclass('public.driver_links')"):
                    legacy = await conn.fetchrow(
                        "SELECT trucksbook_user_id,trucksbook_name FROM driver_links WHERE discord_user_id=$1 AND trucksbook_name<>('__unlinked_driver_'||discord_user_id::text||'__')", user_id)

    accounts = {}
    for provider in ('trucksbook', 'trucky'):
        link = next((r for r in links if r['provider'] == provider), None)
        claim = next((r for r in claims if r['provider'] == provider), None)
        source = link or claim
        status=account_status(link,claim,provider)
        if sequence and status=='Verified' and provider not in verified_sources:status='Linked'
        accounts[provider] = dict(status=status,
            account_id=source['provider_account_id'] if source else None,
            display_name=source['provider_display_name'] if source else None)
    # Retain previously linked accounts even when older rows have no numeric ID.
    # This is a read-only display fallback, never independent ownership evidence.
    if legacy and not any(r['provider'] == 'trucksbook' for r in links):
        accounts['trucksbook'] = dict(status='Linked',
            account_id=str(legacy['trucksbook_user_id']) if legacy['trucksbook_user_id'] is not None else None,
            display_name=legacy['trucksbook_name'])
    steam_verified = bool(steam and steam['verified_at'] is not None)
    ready = bool(steam_verified and profile and profile['status'] == 'active'
                 and session and session['status'] == 'approved'
                 and (haulmp_verified or automatic_finish_ready or staff_step5_approved or any(a['status'] in ('Linked', 'Verified') for a in accounts.values())))
    return dict(session=dict(session) if session else None,
                steam_id64=steam['steam_id64'] if steam_verified else None,
                steam_status='Verified' if steam_verified else 'Pending' if steam_pending else 'Not Linked',
                accounts=accounts, ready=ready,haulmp_requested=haulmp_selected,haulmp_verified=haulmp_verified,
                onboarding_sequence=sequence,skipped_sources=skipped,verified_sources=verified_sources,
                assigned_driver_number=number,staff_step5_approved=staff_step5_approved,automatic_finish_ready=automatic_finish_ready,
                **({'selected_sources':selected} if selection_enabled else {}))


async def link_supported_account(pool, user_id, provider, account_id, canonical_name, *, channel_id=None):
    """Provider existence/membership lookup allows Linked, not ownership Verified.

    Caller must use the existing provider lookup, never a supplied display name.
    No historical tables, provider ownership flags or mileage are written.
    """
    if not enabled():
        raise ValueError('V2 registration is not enabled for this deployment')
    if provider not in ('trucksbook', 'trucky') or not isinstance(account_id, str) or not re.fullmatch(r'[0-9]{1,30}', account_id) or int(account_id) <= 0:
        raise ValueError('Use a numeric provider account ID')
    if not isinstance(canonical_name, str) or not canonical_name.strip():
        raise ValueError('Provider account lookup did not return an account name')
    async with pool.acquire() as conn:
        async with conn.transaction():
            from unified_driver_profiles import lock_active_registration
            await lock_active_registration(conn, user_id)
            session = await conn.fetchrow('SELECT status,verification_channel_id FROM unified_registration_sessions WHERE discord_user_id=$1 FOR UPDATE', user_id)
            if not session or session['status'] == 'cancelled':
                raise ValueError('Start /register first')
            import onboarding_sequence
            if onboarding_sequence.selection_enabled():
                if channel_id is None or session['verification_channel_id']!=channel_id or not await onboarding_sequence.locked_provider_stage_allowed(conn,user_id,channel_id,provider):
                    raise ValueError('This provider step is no longer current. Use !providers and follow the latest numbered step.')
            if not await conn.fetchval('SELECT EXISTS(SELECT 1 FROM unified_steam_links WHERE discord_user_id=$1 AND verified_at IS NOT NULL)', user_id):
                raise ValueError('Verify Steam first using !linksteam')
            link = await conn.fetchrow('SELECT provider_account_id FROM unified_provider_links WHERE discord_user_id=$1 AND provider=$2 FOR UPDATE', user_id, provider)
            claim = await conn.fetchrow('SELECT provider_account_id FROM unified_provider_claims WHERE discord_user_id=$1 AND provider=$2 FOR UPDATE', user_id, provider)
            if any(r and r['provider_account_id'] != account_id for r in (link, claim)):
                raise ValueError('An existing account is recorded; contact management to change it')
            conflict = await conn.fetchval('''SELECT EXISTS(
                SELECT 1 FROM unified_provider_links WHERE provider=$1 AND provider_account_id=$2 AND discord_user_id<>$3
                UNION ALL SELECT 1 FROM unified_provider_claims WHERE provider=$1 AND provider_account_id=$2 AND discord_user_id<>$3
            )''', provider, account_id, user_id)
            if conflict:
                raise ValueError('This account is already recorded for another driver')
            await conn.execute('''INSERT INTO unified_provider_claims
                (discord_user_id,provider,provider_account_id,provider_display_name)
                VALUES($1,$2,$3,$4) ON CONFLICT(discord_user_id,provider) DO NOTHING''', user_id, provider, account_id, canonical_name)
            await conn.execute('''INSERT INTO unified_provider_links
                (provider,provider_account_id,discord_user_id,provider_display_name)
                VALUES($1,$2,$3,$4) ON CONFLICT(discord_user_id,provider) DO NOTHING''', provider, account_id, user_id, canonical_name)
    return await complete_if_ready(pool, user_id)


async def complete_if_ready(pool, user_id, channel_id=None):
    if not enabled():
        raise ValueError('V2 registration is not enabled for this deployment')
    # Lock session and Steam/provider rows so cancellation and account changes
    # cannot race the onboarding decision. No mileage eligibility is implied.
    async with pool.acquire() as conn:
        async with conn.transaction():
            session = await conn.fetchrow('SELECT status,verification_channel_id FROM unified_registration_sessions WHERE discord_user_id=$1 FOR UPDATE', user_id)
            if not session or session['status'] == 'cancelled':
                return False
            if channel_id is not None and session['verification_channel_id'] != channel_id:
                return False
            profile = await conn.fetchrow('SELECT status FROM unified_driver_profiles WHERE discord_user_id=$1 FOR UPDATE', user_id)
            if not profile or profile['status'] == 'suspended':
                return False
            steam = await conn.fetchrow('SELECT steam_id64,verified_at FROM unified_steam_links WHERE discord_user_id=$1 FOR UPDATE', user_id)
            links = await conn.fetch('SELECT provider FROM unified_provider_links WHERE discord_user_id=$1 FOR UPDATE', user_id)
            if not steam or steam['verified_at'] is None:
                return False
            # Recheck the durable choices inside the same session lock that
            # serialises edits. A stale !finishlinking view must not mark the
            # room completed while a newly selected provider is unresolved.
            import onboarding_sequence
            staff_bypass=False
            if channel_id is not None and onboarding_sequence.selection_enabled():
                from provider_cards import accounts as strict_accounts,haulmp_requested
                from haulmp_link_review import confirmable
                from driver_number_integration import assigned_number
                strict=await strict_accounts(conn,user_id)
                actual={p:{'status': 'Linked' if a['status']=='Linked — verification pending' else a['status']}
                        for p,a in strict.items() if p in onboarding_sequence.ORDER[:2]}
                gate={'steam_status':'Verified','accounts':actual,
                      'selected_sources':await onboarding_sequence.effective_selection(conn,user_id,channel_id),
                      'skipped_sources':await onboarding_sequence.choices(conn,user_id,channel_id),
                      'verified_sources':tuple(p for p in onboarding_sequence.ORDER[:2] if strict[p]['status']=='Verified'),
                      'haulmp_requested':await haulmp_requested(conn,user_id),
                      'haulmp_verified':await confirmable(conn,user_id,channel_id),
                      'assigned_driver_number':assigned_number(user_id)}
                if not onboarding_sequence.can_confirm(gate):
                    if not onboarding_sequence.staff_step5_eligible(gate):return False
                    gate['automatic_finish_ready']=await onboarding_sequence.automatic_finish_ready(
                        conn,user_id,steam,gate['assigned_driver_number'],gate['selected_sources'],
                        gate['skipped_sources'],strict,gate['haulmp_requested'])
                    if not gate['automatic_finish_ready']:
                        gate['staff_step5_approved']=await onboarding_sequence.staff_approval_valid(
                            conn,user_id,channel_id,steam,gate['assigned_driver_number'],gate['selected_sources'],
                            gate['skipped_sources'],strict,gate['haulmp_requested'])
                    if not onboarding_sequence.can_confirm(gate):return False
                    # Legacy field name: this receipt is onboarding-only and
                    # excluded from company TB mileage routing. Do not imply a
                    # staff action when the automatic membership gate succeeded.
                    staff_bypass=True
            if not links and not staff_bypass:
                from haulmp_link_review import confirmable
                if channel_id is None or not await confirmable(conn,user_id,channel_id):
                    return False
            await conn.execute("UPDATE unified_registration_sessions SET status='approved',updated_at=NOW() WHERE discord_user_id=$1 AND status<>'approved'", user_id)
            await conn.execute("UPDATE unified_driver_profiles SET status='active',activated_at=COALESCE(activated_at,NOW()) WHERE discord_user_id=$1 AND status='pending'", user_id)
            if channel_id is not None:
                if onboarding_sequence.selection_enabled():
                    await onboarding_sequence.mark_finished(conn,user_id,channel_id)
                # Applicant confirmation completes only this legacy onboarding row;
                # preserve account IDs, mileage and historical profile records.
                if onboarding_sequence.selection_enabled():
                    await conn.execute("""UPDATE driver_verifications SET status='completed',completed_at=NOW(),
                        staff_step5_bypass=$3 WHERE discord_user_id=$1 AND verification_channel_id=$2
                          AND status IN ('pending','confirmed','completed')""",user_id,channel_id,staff_bypass)
                else:
                    await conn.execute("""UPDATE driver_verifications SET status='completed',completed_at=NOW()
                        WHERE discord_user_id=$1 AND verification_channel_id=$2
                          AND status IN ('pending','confirmed','completed')""", user_id, channel_id)
    return True


async def cancel_registration(pool, user_id, channel_id):
    """Cancel onboarding and outstanding sign-ins atomically, retaining links/history."""
    if not enabled():
        raise ValueError('V2 registration is not enabled for this deployment')
    async with pool.acquire() as conn:
        async with conn.transaction():
            session = await conn.fetchrow('''SELECT status,verification_channel_id
                FROM unified_registration_sessions WHERE discord_user_id=$1 FOR UPDATE''', user_id)
            if not session or session['verification_channel_id'] != channel_id:
                raise ValueError('Registration channel does not match')
            await conn.execute("UPDATE unified_registration_sessions SET status='cancelled',updated_at=NOW() WHERE discord_user_id=$1", user_id)
            await conn.execute('''UPDATE unified_steam_auth_states SET consumed_at=NOW()
                WHERE discord_user_id=$1 AND consumed_at IS NULL''', user_id)
            import onboarding_sequence
            if onboarding_sequence.selection_enabled():
                await conn.execute('DELETE FROM driver_onboarding_staff_approvals WHERE discord_user_id=$1 AND verification_channel_id=$2',user_id,channel_id)
            await conn.execute("""UPDATE driver_verifications SET status='cancelled',completed_at=NOW()
                WHERE discord_user_id=$1 AND verification_channel_id=$2
                  AND status IN ('pending','confirmed')""", user_id, channel_id)
    return True


async def list_registration_statuses(pool, page=1, page_size=10):
    """Read a bounded, consistent admin page; return no external account IDs.

    Provider/Steam evidence is read internally only to derive the same statuses
    used by the applicant embed. Registration and mileage tables are not written.
    """
    if not enabled() or os.getenv('AT_V2_ISOLATED_STAGING') != 'YES':
        raise ValueError('Verification overview is available only in isolated staging')
    if type(page) is not int or not 1 <= page <= 1000000:
        raise ValueError('Use a positive page number')
    if type(page_size) is not int or not 1 <= page_size <= 10:
        raise ValueError('Invalid page size')
    async with pool.acquire() as conn:
        async with conn.transaction(isolation='repeatable_read', readonly=True):
            total = await conn.fetchval('SELECT COUNT(*) FROM unified_driver_profiles')
            pages = max(1, (total + page_size - 1) // page_size)
            if page > pages:
                raise ValueError('That verification page does not exist')
            users = await conn.fetch("""
                SELECT p.discord_user_id,p.status AS profile_status,
                       s.verified_at IS NOT NULL AS steam_verified,
                       r.status AS registration_status,
                       EXISTS(SELECT 1 FROM unified_steam_auth_states a
                         WHERE a.discord_user_id=p.discord_user_id
                           AND a.expires_at>NOW() AND a.consumed_at IS NULL) AS steam_pending
                FROM unified_driver_profiles p
                LEFT JOIN unified_steam_links s USING(discord_user_id)
                LEFT JOIN unified_registration_sessions r USING(discord_user_id)
                ORDER BY p.discord_user_id LIMIT $1 OFFSET $2
            """, page_size, (page - 1) * page_size)
            ids = [r['discord_user_id'] for r in users]
            links = await conn.fetch("""
                SELECT discord_user_id,provider,provider_account_id,verified_at
                FROM unified_provider_links WHERE discord_user_id=ANY($1::bigint[])
            """, ids)
            claims = await conn.fetch("""
                SELECT discord_user_id,provider,provider_account_id,status,
                       ownership_confirmed,ownership_evidence_kind
                FROM unified_provider_claims WHERE discord_user_id=ANY($1::bigint[])
            """, ids)
    result = []
    for row in users:
        statuses = {}
        for provider in ('trucksbook', 'trucky'):
            link = next((r for r in links if r['discord_user_id'] == row['discord_user_id'] and r['provider'] == provider), None)
            claim = next((r for r in claims if r['discord_user_id'] == row['discord_user_id'] and r['provider'] == provider), None)
            statuses[provider] = account_status(link, claim, provider)
        complete = (row['registration_status'] == 'approved' and row['steam_verified']
                    and any(v in ('Linked', 'Verified') for v in statuses.values())
                    and row['profile_status'] != 'suspended'
                    and row['registration_status'] != 'cancelled')
        result.append({
            'discord_user_id': row['discord_user_id'],
            'steam': 'Verified' if row['steam_verified'] else 'Pending' if row['steam_pending'] else 'Not Linked',
            **statuses, 'registration': 'Complete' if complete else 'Incomplete',
        })
    return {'page': page, 'pages': pages, 'total': total, 'members': result}

