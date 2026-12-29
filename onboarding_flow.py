"""A&T's concise, durable onboarding messages. Identity and mileage stay elsewhere."""
from pathlib import Path
from io import BytesIO
from functools import lru_cache
from PIL import Image, ImageOps
import discord
import onboarding_sequence

LOGO=Path(__file__).resolve().parent/'assets/tachograph/company-logo.webp'
ART=Path(__file__).resolve().parent/'assets/onboarding'
RECRUITMENT_BANNER='recruitment-team.png'
WELCOME_BANNER='welcome-driver.png'
SCHEMA='''
CREATE TABLE IF NOT EXISTS driver_onboarding_flow (
    discord_user_id BIGINT NOT NULL, channel_id BIGINT NOT NULL,
    welcome_message_id BIGINT, phase INTEGER NOT NULL DEFAULT 0,
    last_failure_key TEXT, PRIMARY KEY(discord_user_id,channel_id)
);
ALTER TABLE driver_onboarding_flow ADD COLUMN IF NOT EXISTS recruitment_banner_message_id BIGINT;
ALTER TABLE driver_onboarding_flow ADD COLUMN IF NOT EXISTS welcome_banner_message_id BIGINT;
ALTER TABLE driver_onboarding_flow ADD COLUMN IF NOT EXISTS completion_message_id BIGINT;
ALTER TABLE driver_onboarding_flow ADD COLUMN IF NOT EXISTS transcript_message_id BIGINT;
'''


def panel(title,description,kind='info'):
    colour={'info':0x16BFF0,'success':0x36C997,'error':0xE47757}[kind]
    embed=discord.Embed(title=title,description=description,colour=colour)
    embed.set_author(name='A&T TRANSPORT LTD • DRIVER ONBOARDING')
    embed.set_footer(text='Driven Beyond Horizons • Need help? Ask A&T Management in this room.')
    return embed


@lru_cache(maxsize=1)
def logo_png():
    with Image.open(LOGO) as source:
        image=ImageOps.contain(source.convert("RGBA"),(144,64),Image.Resampling.LANCZOS)
    output=BytesIO()
    image.save(output,"PNG")
    return output.getvalue()


async def send(channel,embed,visual=None,**kwargs):
    # The brand artwork is only sent at the beginning/end. A stage guide,
    # when present, occupies the full-width image; never attach a logo-only
    # image or inject a thumbnail into intermediate messages.
    if visual:
        path=ART/f'{visual}.png'
        if path.is_file():
            embed.set_image(url='attachment://'+path.name)
            return await channel.send(embed=embed,file=discord.File(path,filename=path.name),
                allowed_mentions=discord.AllowedMentions.none(),**kwargs)
    return await channel.send(embed=embed,allowed_mentions=discord.AllowedMentions.none(),**kwargs)


async def _post_banner_once(pool,channel,user_id,*,opening):
    """One standalone banner per registration channel with durable IDs.

    Commit the banner before sending an embed, so an embed failure cannot
    roll back the banner marker. Discord's deterministic enforced nonce also
    deduplicates a retry when its successful response was lost.
    """
    column='recruitment_banner_message_id' if opening else 'welcome_banner_message_id'
    completed_column='welcome_message_id' if opening else 'completion_message_id'
    filename=RECRUITMENT_BANNER if opening else WELCOME_BANNER
    path=ART/filename
    if not path.is_file():
        # Banner delivery is presentation-only and must not interrupt
        # registration/role handoff if an asset or upload is unavailable.
        print(f"ONBOARDING BANNER ASSET UNAVAILABLE type={'recruitment' if opening else 'welcome'}",flush=True)
        return False
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute('INSERT INTO driver_onboarding_flow(discord_user_id,channel_id) VALUES($1,$2) ON CONFLICT DO NOTHING',user_id,channel.id)
            saved=await conn.fetchrow(f'SELECT {column},{completed_column} FROM driver_onboarding_flow WHERE discord_user_id=$1 AND channel_id=$2 FOR UPDATE',user_id,channel.id)
            if saved[column] or saved[completed_column]:
                return False
            try:
                message=await channel.send(file=discord.File(path,filename=filename),
                    allowed_mentions=discord.AllowedMentions.none(),
                    nonce=f"{'r' if opening else 'w'}{channel.id}")
            except (discord.HTTPException,OSError) as error:
                # An image upload can never block Steam/account instructions
                # or the acknowledgment of an already-successful role handoff.
                print(f"ONBOARDING BANNER DELIVERY UNAVAILABLE type={'recruitment' if opening else 'welcome'} error={type(error).__name__}",flush=True)
                return False
            await conn.execute(f'UPDATE driver_onboarding_flow SET {column}=$3 WHERE discord_user_id=$1 AND channel_id=$2',
                user_id,channel.id,message.id)
            return True


async def send_recruitment_banner_once(pool,channel,user_id):
    """Opening banner before either the unified or the legacy first embed."""
    return await _post_banner_once(pool,channel,user_id,opening=True)


async def send_completion_once(pool,channel,user_id,preserve_ticket=False):
    """Caller must have completed the successful applicant role handoff."""
    await _post_banner_once(pool,channel,user_id,opening=False)
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute('INSERT INTO driver_onboarding_flow(discord_user_id,channel_id) VALUES($1,$2) ON CONFLICT DO NOTHING',user_id,channel.id)
            saved=await conn.fetchrow('SELECT completion_message_id FROM driver_onboarding_flow WHERE discord_user_id=$1 AND channel_id=$2 FOR UPDATE',user_id,channel.id)
            if saved['completion_message_id']:
                return False
            message=await send(channel,completion(preserve_ticket=True) if preserve_ticket else completion(),nonce=f'c{channel.id}')
            await conn.execute('UPDATE driver_onboarding_flow SET completion_message_id=$3 WHERE discord_user_id=$1 AND channel_id=$2',
                user_id,channel.id,message.id)
            return True


def steam_signin(url):
    # Steam OpenID URLs exceed Discord's 512-character URL-button limit.
    return panel("🔐 CONNECT STEAM • Your secure sign-in",
        f"**[SIGN IN WITH STEAM — CLICK HERE]({url})**\n\n"
        "**1.** Open the link above.\n"
        "**2.** Sign in to your own Steam account.\n"
        "**3.** Return here — the bot will show the result and your next step.\n\n"
        "This private link expires in **10 minutes**. Do not share it.")


def stage(view):
    if view.get('onboarding_sequence'):return onboarding_sequence.stage(view)
    if view['steam_status']!='Verified': return 1
    if not any(a['status'] in {'Linked','Verified'} for a in view['accounts'].values()): return 2
    return 3


def account_status_panel(view,haulmp_handle=None,*,include_identifiers=True):
    """Compact, readable private onboarding status; linking is not mileage approval."""
    embed=panel("📋 YOUR A&T CONNECTIONS","Your accounts and driver number update automatically. Follow the current numbered step.")
    steam=view.get('steam_status')
    if steam=='Verified':
        steam_name='✅ Steam — Connected'
        steam_value=f"[Confirmed Steam account](https://steamcommunity.com/profiles/{view['steam_id64']})" if include_identifiers and view.get('steam_id64') else "Steam sign-in confirmed"
    elif steam=='Pending':
        steam_name='⏳ Steam — Awaiting sign-in';steam_value="Return here after signing in."
    else:
        steam_name='⚪ Steam — Not connected';steam_value="Use **!linksteam**"
    embed.add_field(name=steam_name,value=steam_value,inline=False)
    def skipped(source):
        selected=view.get('selected_sources')
        return source in view.get('skipped_sources',()) or (selected is not None and source not in selected)
    for provider,label in (('trucksbook','TrucksBook'),('trucky','Trucky')):
        account=view.get('accounts',{}).get(provider,{})
        status=account.get('status','Not Linked')
        if status in ('Linked','Verified'):
            marker='✅ Connected'
            value=discord.utils.escape_markdown(account.get('display_name') or 'Linked account')[:150] if include_identifiers else 'Account connected.'
            if include_identifiers and account.get('account_id'):value+=f" • ID `{account['account_id']}`"
        elif status=='Pending':
            marker='⏳ Pending';value='Account link awaiting confirmation.'
        elif skipped(provider):
            marker='⏭ Skipped';value='Platform not selected.'
        else:
            marker='⚪ Not connected';value='Optional platform.'
        icon,display=marker.split(' ',1)
        embed.add_field(name=f"{icon} {label} — {display}",value=value,inline=False)
    if view.get('haulmp_requested'):
        marker='✅ Linked' if not view.get('haulmp_verified') else '✅ Verified'
        handle=discord.utils.escape_markdown(str(haulmp_handle))[:80] if include_identifiers and haulmp_handle else None
        value=(f"**{handle}** • " if handle else '')+('A&T membership confirmed' if not view.get('haulmp_verified') else 'A&T membership and identity confirmed')
    elif skipped('haulmp'):
        marker='⏭ Skipped';value='Platform not selected.'
    else:
        marker='⚪ Not connected';value='Optional platform.'
    icon,display=marker.split(' ',1)
    embed.add_field(name=f"{icon} HaulMP — {display}",value=value,inline=False)
    if onboarding_sequence.assigned_number(view.get('assigned_driver_number')):
        number_copy=f"**{view['assigned_driver_number']:03d}** • Given to you. No $getnumber needed."
        if view.get('staff_step5_approved'):number_copy+="\nStep 5 approved by A&T staff."
        elif onboarding_sequence.can_confirm(view):number_copy+="\nReady to finish linking."
        elif onboarding_sequence.staff_step5_eligible(view):number_copy+="\nIf stuck, ask authorised staff to use `!skipnumber`."
        embed.add_field(name="✅ Driver number — assigned",value=number_copy,inline=False)
    else:
        embed.add_field(name="⚪ Driver number — Awaiting assignment",value="Follow Step 5 when prompted.",inline=False)
    embed.set_footer(text="Account connection and verified mileage eligibility are checked separately.")
    return embed


def registration_summary_panel(view,*,member_name=None,active_driver=False,staff=False,haulmp_handle=None):
    """Same platform panel for self and staff. Staff sees connection status only."""
    embed=account_status_panel(view,haulmp_handle=haulmp_handle if not staff else None,
                               include_identifiers=not staff)
    embed.set_author(name="A&T TRANSPORT LTD • REGISTRATION")
    if staff:
        name=discord.utils.escape_markdown(str(member_name or "A&T member"))[:100]
        embed.title=f"📋 A&T REGISTRATION • {name}"
        embed.description="Private staff view • Connection status only."
    else:
        embed.title="📋 YOUR A&T REGISTRATION"
        embed.description="Your current linked accounts and assigned driver number."
    if active_driver:
        access="✅ A&T driver access active"
        guidance="Current A&T driver." if staff else "You can add accounts via **/register**."
    elif view.get('onboarding_sequence') and onboarding_sequence.can_confirm(view):
        access="⏳ Ready to finish linking"
        guidance="Driver role not yet granted." if staff else "Use **!finishlinking** in your private room."
    elif view.get('ready'):
        access="⏳ Registration recorded"
        guidance="Driver role not yet granted."
    else:
        access="⏳ Registration incomplete"
        guidance="Onboarding not completed." if staff else "Use **/register** to continue your private setup."
    # Replace onboarding-specific numbered instructions on the overview.
    if staff or active_driver:
        for index,field in enumerate(embed.fields):
            if field.name.startswith("⚪ Steam"):
                embed.set_field_at(index,name=field.name,value="Steam not connected.",inline=False)
            elif field.name.startswith("⏳ Steam"):
                embed.set_field_at(index,name=field.name,value="Steam sign-in pending.",inline=False)
            elif field.name.startswith("✅ Driver number"):
                embed.set_field_at(index,name=field.name,value=f"**{view['assigned_driver_number']:03d}** • Assigned to driver." if staff else f"**{view['assigned_driver_number']:03d}** • Given to you.",inline=False)
            elif field.name.startswith("⚪ Driver number"):
                embed.set_field_at(index,name=field.name,value="Not assigned.",inline=False)
    embed.add_field(name=access,value=guidance,inline=False)
    embed.set_footer(text="Connection status does not grant verified mileage credit. Read only.")
    return embed


def sequence_instruction(view):
    step=onboarding_sequence.stage(view)
    if step==0:
        return panel('🧭 CHOOSE YOUR TRACKING PLATFORMS',
            'Choose every platform you use in the menu below. Existing accounts are retained. The bot guides you in order: TrucksBook → Trucky → HaulMP.\n\n'
            'Skip only additional platforms you do not use. Existing accounts remain connected. Connect at least one platform; when your number is reserved, finish linking. Staff can help if you get stuck. To change choices later, type:\n```\n!providers\n```\n'
            'No devices or roles are changed by this choice.')
    if step==1:
        return panel('🔐 STEP 1 OF 6 • Connect Steam (required)',
            '**1.** Copy this command into this room:\n```\n!linksteam\n```\n**2.** Open the one-time sign-in link.\n'
            '**3.** Sign in to your own Steam account and return.\n\nThe link expires in 10 minutes. '
            'Do not share it. Steam verification cannot be skipped.')
    if step==2:
        return panel('🚛 STEP 2 OF 6 • TrucksBook (optional)',
            '**1.** Open your own TrucksBook profile.\n**2.** Copy only the number after /profile/ in the URL.\n'
            '**3.** Tap **Connect TrucksBook** if shown, or copy this command and add your number after a space:\n```\n!trucksbook\n```\nUse `!trucksbook YOUR_ID` (example: `!trucksbook 123456`).\n\n'
            'The bot checks your A&T membership. Linking is not ownership verification. '
            'Do not use TrucksBook? Press **Skip TrucksBook** (or type `!skip`).')
    if step==3:
        return panel('🚚 STEP 3 OF 6 • Trucky (optional)',
            '**1.** Open your own Trucky Hub profile/account.\n**2.** Find your numeric account ID.\n'
            '**3.** Tap **Connect Trucky** if shown, or copy this command and add your number after a space:\n```\n!trucky\n```\nUse `!trucky YOUR_ID` (example: `!trucky 209123`).\n\n'
            'The bot checks A&T membership. Independent ownership verification is separate. '
            'Do not use Trucky? Press **Skip Trucky** (or type `!skip`).')
    if step==4:
        from provider_cards import haulmp_public_reporting_active
        return panel('🌐 STEP 4 OF 6 • HaulMP (optional)',
            '**1.** Sign in to your own HaulMP account and join A&T.\n'
            '**2.** Tap **Connect HaulMP** if shown, or copy this command and add your exact username or official forum profile URL after a space:\n```\n!haulmp\n```\n'
            '**3.** The bot checks your exact username against the public A&T roster. '
            + ('Public mileage reporting is separate from verified mileage credit, which requires a secure account link.\n\n' if haulmp_public_reporting_active() else 'Mileage tracking will require a secure account-linking API.\n\n') +
            'A username or forum link alone cannot verify identity or award mileage. Do not use HaulMP? Press **Skip HaulMP** (or type `!skip`).')
    labels={'trucksbook':'TrucksBook','trucky':'Trucky','haulmp':'HaulMP'}
    rows=[]
    for provider in onboarding_sequence.ORDER:
        status=view.get('accounts',{}).get(provider,{}).get('status','Not linked')
        if provider=='haulmp':
            status='Verified' if view.get('haulmp_verified') else 'A&T member confirmed' if view.get('haulmp_requested') else status
        if (provider in view.get('skipped_sources',()) or (view.get('selected_sources') is not None and provider not in view['selected_sources'])) and status.lower()=='not linked':status='Skipped'
        rows.append(f'**{labels[provider]}:** {status}')
        if provider=='haulmp' and view.get('haulmp_requested') and not view.get('haulmp_verified'):
            from provider_cards import haulmp_reporting_summary
            rows.extend(haulmp_reporting_summary())
    details='\n'.join(rows)+'\n\n'
    if step==5:
        if onboarding_sequence.assigned_number(view.get('assigned_driver_number')):
            details+=f"**Driver number {view['assigned_driver_number']:03d} assigned to you.** No need to run `$getnumber` again.\n\n"
            details+='Complete the remaining tracking-account checks, or ask authorised A&T recruitment staff to approve Step 5 in this room using `!skipnumber`. Your existing number does not need to be reissued.'
            return panel('🔗 STEP 5 OF 6 • Complete account checks',details)
        if onboarding_sequence.can_request_number(view):
            details+='Your connected accounts are ready for number reservation. Copy this command to reserve your unique driver number:\n```\n$getnumber\n```\nNo Driver role is granted yet.'
            if not onboarding_sequence.eligible_provider(view):
                details+='\nAfter reservation, use `!finishlinking`. Mileage verification is separate; ask staff only if you get stuck.'
        else:
            details+='Verify Steam, complete every selected platform choice and connect at least one tracking account first. If you skipped a platform by mistake, use `!providers reset` to revisit it. Existing accounts stay connected.'
        return panel('🔢 STEP 5 OF 6 • Reserve driver number (required)',details)
    details+=f"**Assigned driver number:** {view['assigned_driver_number']:03d} • given to you. No `$getnumber` needed.\n\n"
    if view.get('staff_step5_approved'):
        details+='**Step 5 approved by A&T staff.** This permits onboarding only; independent tracking and mileage checks remain unchanged.\n\n'
    details+='Check your accounts, then copy:\n```\n!finishlinking\n```\nOnly this final command can complete onboarding and grant Driver role. You can add accounts later via /register.'
    return panel('🏁 STEP 6 OF 6 • Finish linking (required)',details)


def instruction(view):
    if view.get('onboarding_sequence'):return sequence_instruction(view)
    step=stage(view)
    if step==1:
        return panel('🔐 STEP 1 OF 3 • Connect Steam',
            '**Type this in this room:**\n```\n!linksteam\n```\n'
            'Then click the **Sign in with Steam** link in the bot’s reply, sign in to your own account, and return here.\n\n'
            '✅ The bot will tell you when Steam is verified.\n'
            'Keep your sign-in link private. It expires after 10 minutes.')
    if step==2:
        return panel('🚛 STEP 2 OF 3 • Link a tracking account',
            '**Choose TrucksBook, Trucky, or both.**\nUse the account you drive with for A&T.\n\n'
            '**TrucksBook:**\n`!trucksbook YOUR_ID`\n'
            '**Trucky:**\n`!trucky YOUR_ID`\n\n'
            '**Replace `YOUR_ID` with the number from your profile URL.**\n'
            'Example only: `!trucksbook 123456`\nDo not enter your username or the whole URL.\n\n'
            'The bot will check the account and show the result here.')
    accounts='\n'.join('✅ **'+name.title()+':** '+discord.utils.escape_markdown(a['display_name'] or 'Linked')
        for name,a in view['accounts'].items() if a['status'] in {'Linked','Verified'})
    return panel('🏁 STEP 3 OF 3 • Finish your registration',
        accounts+'\n\n**Check that these are your accounts.**\n'
        'Want to add the other tracker first? Use `!trucksbook YOUR_ID` or `!trucky YOUR_ID`.\n\n'
        '**Ready? Type:**\n```\n!confirm\n```\n'
        'Wrong account? Ask Management here before confirming.\n\n'
        'Linking connects your profile. Driving mileage is checked separately.')


def completion(preserve_ticket=False):
    return panel('✅ YOU’RE REGISTERED • Welcome to A&T!',
        '**Your accounts are connected.**\n\n'
        'Open <#1553821609331138580> and type **`!profile`**.\n'
        'Use **View Back / View Front** to flip your card.\n\n'
        '🌍 **`/change country`** — choose your flag.\n'
        '🚛 **`/change truck`** — choose your fleet truck.\n'
        '🚚 **`/change trailer`** — choose a compatible trailer or oversized load.\n'
        '📋 **`/myregistration`** — check linked accounts.\n\n' +
        ('**Recruitment will close this ticket after the staff-only transcript is saved.**\nYour saved profile stays with you.' if preserve_ticket else '**This private room closes after a staff-only transcript is safely saved (about 30 seconds).**\nYour saved profile stays with you.'), 'success')


async def advance(pool,channel,user_id,view,controls=None):
    await send_recruitment_banner_once(pool,channel,user_id)
    step=stage(view)
    seq=view.get('onboarding_sequence')
    phase=(20 if step==0 else 27 if step==5 and onboarding_sequence.assigned_number(view.get('assigned_driver_number')) else 26 if step==5 and onboarding_sequence.can_request_number(view) else step+10) if seq else step
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute('INSERT INTO driver_onboarding_flow(discord_user_id,channel_id) VALUES($1,$2) ON CONFLICT DO NOTHING',user_id,channel.id)
            saved=await conn.fetchrow('SELECT phase,welcome_message_id FROM driver_onboarding_flow WHERE discord_user_id=$1 AND channel_id=$2 FOR UPDATE',user_id,channel.id)
            if not saved['welcome_message_id']:
                message=await send(channel,panel('🪪 WELCOME ABOARD • What happens next?',
                    'This is your **private A&T setup room**.\n\n'
                    + ('**1. Connect Steam** — required.\n**2. TrucksBook** — optional.\n'
                       '**3. Trucky** — optional.\n**4. HaulMP** — optional.\n**5. Reserve your driver number** — required.\n**6. Finish linking** — required.\n\n'
                       'Each tracker is optional individually, but you must connect at least one. Authorised Recruitment staff can help skip an unused tracker here.\n\n'
                       if seq else '**1. Connect Steam** — confirm your gaming account.\n'
                       '**2. Link your tracker** — TrucksBook, Trucky, or both.\n'
                       '**3. Finish** — open your personal driver card.\n\n') +
                    'Follow **one message at a time**. The bot will guide you.\n'
                    'Only you and authorised A&T staff can see this room.\n'
                    'Started by mistake? Type `!cancel`.'))
                await conn.execute('UPDATE driver_onboarding_flow SET welcome_message_id=$3 WHERE discord_user_id=$1 AND channel_id=$2',user_id,channel.id,message.id)
            if phase!=saved['phase']:
                if (saved['phase']==1 and phase>=2) or (saved['phase']==11 and phase>=12):
                    await send(channel,panel('✅ STEAM VERIFIED',
                        '**Your Steam sign-in worked.**\nYou can now link your tracking account below.', 'success'))
                kwargs={}
                if seq and step in range(1,7) and not (step==5 and (not onboarding_sequence.can_request_number(view) or onboarding_sequence.assigned_number(view.get('assigned_driver_number')))):
                    kwargs['visual']=('steam','trucksbook','trucky','haulmp','getnumber','finishlinking')[step-1]
                if controls is not None:
                    ui=controls(user_id,channel.id,view)
                    if ui is not None:kwargs['view']=ui
                await send(channel,instruction(view),**kwargs)
                await conn.execute('UPDATE driver_onboarding_flow SET phase=$3,last_failure_key=NULL WHERE discord_user_id=$1 AND channel_id=$2',user_id,channel.id,phase)


async def failure(pool,channel,user_id,reason,event_key):
    explanations={
        'expired':'Your sign-in link has expired or was already used.',
        'cancelled':'Steam sign-in was cancelled. Your account was not changed.',
        'unavailable':'Steam is temporarily unavailable. Please try again shortly.',
        'failed':'The Steam sign-in could not be verified. Please check you are using your own Steam account.',
        'account_conflict':'This Steam account is already linked to another A&T driver. No identity was transferred. Ask Management to check the existing link before trying again.',
        'identity_change':'A different Steam identity is already recorded. No account was changed. Ask Management to review the link before retrying.',
        'registration_unavailable':'Your registration is no longer active. Ask Recruitment to confirm your registration in this room.',
        'assertion_rejected':'Steam did not confirm your sign-in. Request a fresh sign-in link and use your own account.'}
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute('INSERT INTO driver_onboarding_flow(discord_user_id,channel_id) VALUES($1,$2) ON CONFLICT DO NOTHING',user_id,channel.id)
            old=await conn.fetchval('SELECT last_failure_key FROM driver_onboarding_flow WHERE discord_user_id=$1 AND channel_id=$2 FOR UPDATE',user_id,channel.id)
            if old==event_key: return
            await send(channel,panel('⚠️ STEAM NOT CONNECTED • Try again',
                explanations.get(reason,explanations['failed'])+'\n\n'+
                ('**Contact Management in this room before retrying.**' if reason in ('account_conflict','identity_change','registration_unavailable') else
                 '**Return to this room and type:**\n```\n!linksteam\n```\n'
                 'Use the new link and sign in to your own Steam account.\n'
                 'Still stuck? Ask Management in this room.'),'error'))
            await conn.execute('UPDATE driver_onboarding_flow SET last_failure_key=$3 WHERE discord_user_id=$1 AND channel_id=$2',user_id,channel.id,event_key)
